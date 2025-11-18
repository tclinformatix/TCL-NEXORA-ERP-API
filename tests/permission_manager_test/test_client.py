"""
Test Cases for HRMPermissionClient

Tests cover:
- HMAC signature generation
- Cache key generation
- Permission checking with cache
- Network requests to HRM
- Fallback cache behavior
- Error handling
- Real scenarios
"""

import hashlib
import hmac
import json
import time
from unittest.mock import patch, MagicMock, Mock
from django.test import TestCase, override_settings
from django.core.cache import cache
import requests

from permission_manager.client import HRMPermissionClient, PermissionError


class HRMPermissionClientTestCase(TestCase):
    """Test HRMPermissionClient core functionality"""
    
    def setUp(self):
        """Set up test fixtures"""
        cache.clear()
        self.user_id = 123
        self.feature = 'Projects'
        self.action = 'Create'
        self.company_id = 1
        
        
    
    def tearDown(self):
        """Clean up after tests"""
        cache.clear()
    
    # ========================================================================
    # HMAC Signature Tests
    # ========================================================================
    
    @override_settings(SERVICE_AUTH_SECRET='test-secret-key')
    def test_generate_signature_success(self):
        """Test HMAC signature generation with valid inputs"""
        service_name = 'erp-service'
        timestamp = '1642345678.123'
        body = '{"user_id": 123}'
        signature = HRMPermissionClient._generate_signature(
            service_name, timestamp, body
        )
        
        # Verify signature is valid HMAC-SHA256
        self.assertIsInstance(signature, str)
        self.assertEqual(len(signature), 64)  # SHA256 hex is 64 chars
        
        # Verify signature is reproducible
        signature2 = HRMPermissionClient._generate_signature(
            service_name, timestamp, body
        )
        self.assertEqual(signature, signature2)
    
    @override_settings(SERVICE_AUTH_SECRET='test-secret-key')
    def test_generate_signature_different_inputs(self):
        """Test that different inputs produce different signatures"""
        timestamp = str(time.time())
        
        sig1 = HRMPermissionClient._generate_signature(
            'service1', timestamp, '{"test": 1}'
        )
        sig2 = HRMPermissionClient._generate_signature(
            'service2', timestamp, '{"test": 1}'
        )
        sig3 = HRMPermissionClient._generate_signature(
            'service1', timestamp, '{"test": 2}'
        )
        
        self.assertNotEqual(sig1, sig2)
        self.assertNotEqual(sig1, sig3)
        self.assertNotEqual(sig2, sig3)
    
    @override_settings(SERVICE_AUTH_SECRET=None)
    def test_generate_signature_no_secret(self):
        """Test signature generation fails without secret"""
        with self.assertRaises(AttributeError):
            HRMPermissionClient._generate_signature(
                'service', '123', 'body'
            )
    
    # ========================================================================
    # Cache Key Tests
    # ========================================================================
    
    def test_get_cache_key_consistency(self):
        """Test cache key is consistent for same inputs"""
        key1 = HRMPermissionClient._get_cache_key(
            'test', 'user123', 'Projects', 'create'
        )
        key2 = HRMPermissionClient._get_cache_key(
            'test', 'user123', 'Projects', 'create'
        )
        
        self.assertEqual(key1, key2)
    
    def test_get_cache_key_uniqueness(self):
        """Test different inputs produce different cache keys"""
        key1 = HRMPermissionClient._get_cache_key(
            'test', 'user123', 'Projects', 'create'
        )
        key2 = HRMPermissionClient._get_cache_key(
            'test', 'user456', 'Projects', 'create'
        )
        key3 = HRMPermissionClient._get_cache_key(
            'test', 'user123', 'Invoices', 'create'
        )
        
        self.assertNotEqual(key1, key2)
        self.assertNotEqual(key1, key3)
        self.assertNotEqual(key2, key3)
    
    def test_get_cache_key_format(self):
        """Test cache key has expected format"""
        key = HRMPermissionClient._get_cache_key('prefix', 'arg1', 'arg2')
        
        self.assertTrue(key.startswith('prefix:'))
        self.assertEqual(len(key.split(':')[1]), 16)  # Hash is 16 chars
    
    # ========================================================================
    # Permission Check - Cache Hit Tests
    # ========================================================================
    
    def test_check_permission_cache_hit(self):
        """Test permission check returns cached result"""
        # Set up cache
        cache_key = HRMPermissionClient._get_cache_key(
            HRMPermissionClient.CACHE_PREFIX_FEATURE_CHECK,
            self.user_id, self.feature, self.action, '', ''
        )
        cache.set(cache_key, True, 300)
        
        # Check permission (should use cache)
        result = HRMPermissionClient.check_user_permission(
            user_id=self.user_id,
            feature=self.feature,
            action=self.action,
            company_id=self.company_id
        )
        
        self.assertTrue(result)
    
    def test_check_permission_cache_miss_network_success(self):
        """Test permission check makes network request on cache miss"""
        # Mock successful HRM response
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'has_permission': True}
        
        with patch('requests.post', return_value=mock_response) as mock_post:
            result = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Verify result
            self.assertTrue(result)
            
            # Verify network call was made
            mock_post.assert_called_once()
            
            # Verify request was properly formatted
            call_args = mock_post.call_args
            self.assertIn('headers', call_args.kwargs)
            self.assertIn('X-Service-Name', call_args.kwargs['headers'])
            self.assertIn('X-Service-Signature', call_args.kwargs['headers'])
    
    def test_check_permission_with_company_filter(self):
        """Test permission check includes company_id in request"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'has_permission': True}
        
        with patch('requests.post', return_value=mock_response) as mock_post:
            result = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Verify company_id in request
            call_args = mock_post.call_args
            request_data = json.loads(call_args.kwargs['data'])
            self.assertEqual(request_data['company_id'], self.company_id)
    
    def test_permission_result_cached_after_network_call(self):
        """Test permission result is cached after successful network call"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'has_permission': True}
        
        with patch('requests.post', return_value=mock_response):
            # First call - network request
            result1 = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Second call - should use cache
            result2 = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            self.assertEqual(result1, result2)
            
            # Verify cache has the value
            cache_key = HRMPermissionClient._get_cache_key(HRMPermissionClient.CACHE_PREFIX_FEATURE_CHECK,
                                                           self.user_id,self.feature,self.action,self.company_id,'')
            cached_value = cache.get(cache_key)
            self.assertTrue(cached_value)
    
    def test_fallback_cache_set_on_success(self):
        """Test fallback cache is set with longer TTL"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'has_permission': True}
        
        with patch('requests.post', return_value=mock_response):
            HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Verify fallback cache exists
            cache_key = HRMPermissionClient._get_cache_key(
                HRMPermissionClient.CACHE_PREFIX_FEATURE_CHECK,
                self.user_id, self.feature, self.action, self.company_id,''
            )
            fallback_value = cache.get(f"{cache_key}:fallback")
            self.assertTrue(fallback_value)
    
    def test_fallback_cache_used_when_hrm_down(self):
        """Test fallback cache is used when HRM service is unavailable"""
        # Set fallback cache
        cache_key = HRMPermissionClient._get_cache_key(
            HRMPermissionClient.CACHE_PREFIX_FEATURE_CHECK,
            self.user_id, self.feature, self.action, self.company_id, ''
        )
        cache.set(f"{cache_key}:fallback", True, 3600)
        
        # Mock HRM service down
        with patch('requests.post', side_effect=requests.ConnectionError):
            result = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Should use fallback cache
            self.assertTrue(result)
    
    def test_deny_when_no_cache_and_hrm_down(self):
        """Test permission denied when HRM down and no cache available"""
        # Mock HRM service down
        with patch('requests.post', side_effect=requests.ConnectionError):
            result = HRMPermissionClient.check_user_permission(
                user_id=self.user_id,
                feature=self.feature,
                action=self.action,
                company_id=self.company_id
            )
            
            # Should deny (fail closed)
            self.assertFalse(result)