import uuid
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.utils.translation import gettext_lazy as _
from django.utils import timezone

"""
ERP Authentication Models

This module defines user models for the ERP system based on authentication
data received from the HRM backend. It provides a Django-compatible user
interface that can be used throughout the ERP application without requiring
a local user database.

Key Features:
- Django User interface compatibility
- Permission and group checking methods
- Business-specific user attributes (employee_id, admin status)
- Thread-safe implementation
- Memory-efficient design

Design Philosophy:
The ERPUser class acts as a proxy for user data stored in the HRM system.
It provides all necessary methods to integrate with Django's authentication
and permission systems while maintaining data consistency with the central
HRM user database.

"""

from django.db import models


class ERPUser:
    """
    User model for ERP system based on HRM authentication data
    
    This class represents a user in the ERP system using data retrieved from
    the HRM backend. It implements Django's user interface, making it compatible
    with Django's built-in authentication and permission systems.
    
    Data Flow:
    1. User authenticates with HRM system and receives JWT token
    2. ERP validates token with HRM service
    3. HRM returns comprehensive user data
    4. ERPUser instance is created from returned data
    5. ERPUser provides Django-compatible interface for permissions/groups
    
    Attributes:
        Core User Data:
            id (int): User ID from HRM database (primary key)
            username (str): User's login username
            email (str): User's email address
            employee_id (str): Business employee identifier
        
        Status Flags:
            is_admin (bool): Business-level admin status
            is_blocked (bool): Account blocked status
            is_verified (bool): Email verification status
            is_active (bool): Account active status
            is_staff (bool): Django staff status (admin panel access)
            is_superuser (bool): Django superuser status
        
        Django Compatibility:
            is_authenticated (bool): Always True for valid ERPUser instances
            is_anonymous (bool): Always False for valid ERPUser instances
            pk (int): Alias for id (Django primary key convention)
        
        Authorization Data:
            permissions (list): List of permission codenames
            groups (list): List of group names
    
    Thread Safety:
        ERPUser instances are immutable after creation, making them thread-safe.
        All data is loaded during initialization and not modified afterwards.
    """
    
    def __init__(self, user_data):
        """
        Initialize ERPUser from HRM authentication response data
        
        This constructor creates an ERPUser instance from the structured data
        returned by the HRM token validation service. It safely handles missing
        fields and provides sensible defaults for optional attributes.
        
        Args:
            user_data (dict): User data from HRM service containing:
                Required fields:
                    - user_id (int): User's database ID
                    - username (str): User's login name
                
                Optional fields:
                    - email (str): User's email address
                    - employee_id (str): Employee identifier
                    - is_admin (bool): Admin status
                    - is_blocked (bool): Blocked status
                    - is_verified (bool): Verification status
                    - is_active (bool): Active status
                    - is_staff (bool): Staff status
                    - is_superuser (bool): Superuser status
                    - permissions (list): Permission codenames
                    - groups (list): Group names
        
        Raises:
            ValueError: If required fields (user_id, username) are missing
            TypeError: If user_data is not a dictionary
        
        Example:
            user_data = {
                'user_id': 123,
                'username': 'john.doe',
                'email': 'john@company.com',
                'employee_id': 'EMP001',
                'is_admin': True,
                'permissions': ['view_reports', 'create_orders'],
                'groups': ['managers', 'sales_team']
            }
            user = ERPUser(user_data)
        """
        
        # Validate input data
        if not isinstance(user_data, dict):
            raise TypeError("user_data must be a dictionary")
        
        # Validate required fields
        if 'user_id' not in user_data:
            raise ValueError("user_data must contain 'user_id'")
        
        if 'username' not in user_data:
            raise ValueError("user_data must contain 'username'")
        
        # Core user identification
        self.id = user_data['user_id']
        self.username = user_data.get('username', '')
        self.email = user_data.get('email', '')
        self.employee_id = user_data.get('employee_id', '')
        self.company_reference_id= user_data.get('company_reference_id', None)
        self.location_reference_id= user_data.get('location_reference_id',None)
        
        # Business-specific status flags
        self.is_admin = user_data.get('is_admin', False)
        self.is_blocked = user_data.get('is_blocked', False)
        self.is_verified = user_data.get('is_verified', False)
        
        # Django-compatible status flags
        self.is_active = user_data.get('is_active', True)
        self.is_staff = user_data.get('is_staff', False)
        self.is_superuser = user_data.get('is_superuser', False)
        
        # Authorization data
        self.permissions = user_data.get('permissions', [])
        self.groups = user_data.get('groups', [])
        
        # Django user interface compatibility
        self.is_authenticated = True  # Always true for valid ERPUser
        self.is_anonymous = False     # Never anonymous for valid ERPUser
        self.pk = self.id            # Django primary key convention
        
        # Ensure permissions and groups are lists
        if not isinstance(self.permissions, list):
            self.permissions = []
        
        if not isinstance(self.groups, list):
            self.groups = []
    
    def __str__(self):
        """
        String representation of the user
        
        Returns:
            str: Username of the user
        """
        return self.username
    
    def __repr__(self):
        """
        Developer-friendly representation of the user
        
        Returns:
            str: Detailed user information for debugging
        """
        return f"ERPUser(id={self.id}, username='{self.username}', employee_id='{self.employee_id}')"
    
    def has_perm(self, permission):
        """
        Check if user has a specific permission
        
        This method implements Django's permission checking interface.
        Superusers automatically have all permissions.
        
        Args:
            permission (str): Permission codename to check
                Examples: 'view_reports', 'create_orders', 'delete_invoices'
        
        Returns:
            bool: True if user has the permission, False otherwise
        
        Permission Format:
            Permissions are typically in format 'action_model' such as:
            - 'view_invoice'
            - 'add_customer'
            - 'change_order'
            - 'delete_product'
        
        Superuser Override:
            Superusers automatically return True for any permission check,
            following Django's standard behavior.
        
        Example:
            if user.has_perm('view_financial_reports'):
                # Allow access to financial reports
                return render_financial_reports()
        """
        # Superusers have all permissions
        if self.is_superuser:
            return True
        
        # Check if permission exists in user's permission list
        return permission in self.permissions
    
    def has_perms(self, permissions):
        """
        Check if user has all specified permissions
        
        This method checks multiple permissions at once, returning True only
        if the user has ALL of the specified permissions.
        
        Args:
            permissions (list): List of permission codenames to check
                Example: ['view_reports', 'export_data', 'send_emails']
        
        Returns:
            bool: True if user has ALL permissions, False otherwise
        
        Behavior:
            - Empty list returns True (vacuous truth)
            - Superusers return True regardless of permissions
            - Regular users must have every permission in the list
        
        Example:
            required_perms = ['view_orders', 'modify_orders', 'cancel_orders']
            if user.has_perms(required_perms):
                # User can perform all order operations
                return render_order_management()
        """
        # Superusers have all permissions
        if self.is_superuser:
            return True
        
        # Check that user has ALL specified permissions
        return all(perm in self.permissions for perm in permissions)
    
    def has_module_perms(self, app_label):
        """
        Check if user has any permissions for a given Django app
        
        This method checks if the user has at least one permission that
        belongs to the specified Django application.
        
        Args:
            app_label (str): Django app label to check
                Examples: 'orders', 'customers', 'inventory', 'reports'
        
        Returns:
            bool: True if user has any permission for the app, False otherwise
        
        Permission Matching:
            Permissions are matched using the format '{app_label}.{permission}'
            For example, app_label 'orders' would match:
            - 'orders.view_order'
            - 'orders.add_order' 
            - 'orders.change_order'
            - 'orders.delete_order'
        
        Django Integration:
            This method is used by Django's admin interface and other
            built-in components to determine app-level access.
        
        Example:
            if user.has_module_perms('financial'):
                # User can access some part of financial module
                show_financial_menu_item()
        """
        # Superusers have access to all modules
        if self.is_superuser:
            return True
        
        # Check if any permission starts with the app label
        permission_prefix = f'{app_label}.'
        return any(perm.startswith(permission_prefix) for perm in self.permissions)
    
    def in_group(self, group_name):
        """
        Check if user is a member of a specific group
        
        Groups provide a way to categorize users and assign permissions
        to multiple users at once. This method checks group membership.
        
        Args:
            group_name (str): Name of the group to check
                Examples: 'managers', 'sales_team', 'accountants', 'hr_staff'
        
        Returns:
            bool: True if user is in the group, False otherwise
        
        Group Usage:
            Groups are often used for:
            - Organizational structure (departments, teams)
            - Role-based access (managers, supervisors)
            - Functional areas (accounting, sales, support)
        
        Example:
            if user.in_group('managers'):
                # Show manager-specific features
                return render_manager_dashboard()
        """
        return group_name in self.groups
    
    def get_user_permissions(self):
        """
        Get all permissions directly assigned to the user
        
        This method returns all permissions that are directly assigned to
        the user account, not including permissions inherited from groups.
        
        Returns:
            list: List of permission codenames
        
        Note:
            In this implementation, all permissions are treated as user
            permissions since we receive a flattened list from HRM service.
        """
        return self.permissions
    
    def get_group_permissions(self):
        """
        Get permissions inherited from group membership
        
        In a traditional Django setup, this would return permissions
        assigned to groups that the user belongs to. Since we receive
        a flattened permission list from HRM, this returns the same
        as get_user_permissions().
        
        Returns:
            list: List of permission codenames
        """
        return self.permissions
    
    def get_all_permissions(self):
        """
        Get all permissions available to the user
        
        This method returns all permissions available to the user,
        including both directly assigned permissions and permissions
        inherited from group membership.
        
        Returns:
            set: Set of unique permission codenames
        
        Django Compatibility:
            Returns a set to match Django's standard behavior and
            ensure uniqueness of permissions.
        """
        return set(self.permissions)
    
    def is_staff_member(self):
        """
        Check if user is a staff member
        
        Staff members typically have access to administrative interfaces
        and management functions.
        
        Returns:
            bool: True if user is staff, False otherwise
        """
        return self.is_staff
    
    def is_administrator(self):
        """
        Check if user is a business administrator
        
        This checks the business-specific is_admin flag, which may
        differ from Django's is_superuser flag.
        
        Returns:
            bool: True if user is a business admin, False otherwise
        """
        return self.is_admin
    
    def get_employee_id(self):
        """
        Get the user's employee ID
        
        Returns:
            str: Employee ID or empty string if not available
        """
        return self.employee_id
    
    def is_account_active(self):
        """
        Check if user account is active and not blocked
        
        Returns:
            bool: True if account is active and not blocked
        """
        return self.is_active and not self.is_blocked


class CustomUserManager(BaseUserManager):
    
    def create_user(self, username, email=None, password=None, **extra_fields):
        if not username:
            raise ValueError(_('The Employee ID field must be set'))
        
        email = self.normalize_email(email) if email else None
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('is_verified', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError(_('Superuser must have is_staff=True.'))
        if extra_fields.get('is_superuser') is not True:
            raise ValueError(_('Superuser must have is_superuser=True.'))

        return self.create_user(username, email, password, **extra_fields)

class ERPUserModel(AbstractBaseUser,PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=100, unique=True)
    email = models.EmailField(_('email address'), blank=True, null=True)
    
    # Add related_name to avoid clashes with auth.User
    groups = models.ManyToManyField(
        'auth.Group',
        verbose_name=_('groups'),
        blank=True,
        related_name='erpuser_set',
        related_query_name='erpuser'
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        verbose_name=_('user permissions'),
        blank=True,
        related_name='erpuser_set',
        related_query_name='erpuser'
    )
    
    # Permissions and status fields
    
    # For HRM Users
    is_admin = models.BooleanField(default=False) #Needed to define user if they are the admin of the system or not. Will get special permissions
    is_blocked = models.BooleanField(default=False) #Needed to block the user from logging in to the system
    is_verified = models.BooleanField(default=False) #Needed to verify the user if they are verified or not. Will be used for email verification

    # For Developers
    is_staff = models.BooleanField(default=False)
    is_superuser = models.BooleanField(default=False) #Needed to login to admin panel of Django
    
    is_active = models.BooleanField(default=True)

    # Timestamps
    date_joined = models.DateTimeField(default=timezone.now)
    last_login = models.DateTimeField(blank=True, null=True)
    
    objects = CustomUserManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = _('ERP User')
        verbose_name_plural = _('ERP Users')

    def __str__(self):
        return f"{self.username}"

    @property
    def employee_id(self):
        return self.username