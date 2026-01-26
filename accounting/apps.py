from django.apps import AppConfig


class AccountingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounting'
    
    def ready(self):
        import accounting.subsidiary_ledger_management.signals
        accounting.subsidiary_ledger_management.signals.auto_register_signals()        
        return super().ready()
