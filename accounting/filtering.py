from authentication.user_handler import UserHandler

class CompanyFilter:
    
    def getHRMUserCompany(self):
        """
        Retrieve the company associated with the HRM user
        
        Returns:
            CompanyModelSnapShot instance or None
        """
        user = UserHandler().get_user_from_request(self)
        if user is None:
            return None
        
        user_type = UserHandler.get_user_type(user)
        if user_type != UserHandler.HRM_USER:
            return None
        
        return UserHandler.get_HRM_user_company(user)