import hmac
import hashlib
import requests
import time
import logging
from django.conf import settings

from authentication.http_session import get_session
from authentication.service_signing import sign_headers

logger = logging.getLogger(__name__)

# Default timeout (seconds) for outbound HRM requests so a hung connection can
# never block a worker indefinitely.
DEFAULT_TIMEOUT = 30

class HRMServiceClient:
    """
    Client for making authenticated requests to HRM API
    Uses the existing service authentication pattern with HMAC signatures
    """

    def __init__(self):
        self.service_name = settings.SERVICE_NAME
        self.service_secret = settings.SERVICE_AUTH_SECRET
        self.base_url = settings.HRM_API_BASE_URL
    
    def _get_auth_headers(self, body='', method='POST', params=None):
        """
        Generate authentication headers for HRM service request

        Args:
            body (str): Request body content (for signature generation)
            method (str): HTTP method, part of the v2 signature
            params (dict): query parameters, part of the v2 signature

        Returns:
            dict: Headers containing service authentication
        """
        headers = sign_headers(
            self.service_name, self.service_secret, body, method=method, params=params,
        )
        headers['Content-Type'] = 'application/json'
        return headers

    def get(self, endpoint, params=None, timeout=DEFAULT_TIMEOUT):
        """
        Make authenticated GET request to HRM API

        Args:
            endpoint (str): API endpoint (e.g., 'companies/')
            params (dict): optional query parameters (e.g. updated_since, page)
            timeout (int): Request timeout in seconds

        Returns:
            Response: requests.Response object or None if failed
        """
        url = f"{self.base_url}{endpoint}"

        # For GET requests, body is empty string
        headers = self._get_auth_headers(body='', method='GET', params=params)
        try:
            logger.debug(f"Making GET request to HRM: {endpoint} params={params}")
            response = get_session().get(url, headers=headers, params=params, timeout=timeout)
            response.raise_for_status()
            logger.debug(f"HRM GET request successful: {endpoint}")
            return response
            
        except requests.exceptions.Timeout:
            logger.error(f"HRM request timeout: {endpoint}")
            return None
            
        except requests.exceptions.ConnectionError as e:
            logger.error(f"HRM connection error: {endpoint} - {str(e)}")
            return None
            
        except requests.exceptions.HTTPError as e:
            logger.error(f"HRM HTTP error: {endpoint} - Status: {e.response.status_code}")
            return None
            
        except Exception as e:
            logger.error(f"HRM request failed: {endpoint} - {str(e)}", exc_info=True)
            return None
    
    def post(self, endpoint, data, timeout=DEFAULT_TIMEOUT):
        """
        Make authenticated POST request to HRM API

        Args:
            endpoint (str): API endpoint
            data (dict): JSON data to send
            timeout (int): Request timeout in seconds

        Returns:
            Response: requests.Response object or None if failed
        """
        import json

        url = f"{self.base_url}{endpoint}"
        body = json.dumps(data)

        # Generate signature with request body
        headers = self._get_auth_headers(body=body)

        try:
            logger.debug(f"Making POST request to HRM: {endpoint}")
            response = get_session().post(url, data=body, headers=headers, timeout=timeout)
            response.raise_for_status()

            logger.debug(f"HRM POST request successful: {endpoint}")
            return response

        except requests.exceptions.Timeout:
            logger.error(f"HRM POST timeout: {endpoint}")
            return None
        except requests.exceptions.ConnectionError as e:
            logger.error(f"HRM POST connection error: {endpoint} - {str(e)}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.error(f"HRM POST HTTP error: {endpoint} - Status: {e.response.status_code}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"HRM POST request failed: {endpoint} - {str(e)}")
            return None

    def check_health(self):
        """
        Check if HRM API is healthy (no authentication required)

        Returns:
            bool: True if healthy, False otherwise
        """
        try:
            response = requests.get(
                f"{self.base_url}sync_provider/health/",
                timeout=5
            )
            return response.status_code == 200
        except requests.exceptions.RequestException as e:
            logger.warning(f"HRM health check failed: {e}")
            return False