from django.core.management.base import BaseCommand
from ...connection import PostGresSQl,MSSM

class Command(BaseCommand):
    help="Manually migrate data from KGECOM System"
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--check-db-health',
            action='store_true',
            help="Check if KGeCom and Nexora database are both healthy"
        )
    
    def handle(self, *args, **options):
        check_db_health=options['check_db_health']
        
        if check_db_health:
            self.stdout.write("Checking KGeCom and Nexora database healths...")
            
            try:
                self.stdout.write("Checking KGeCOM MSSM Database...")
                # connect to KGECOM old MSSM database
                mssm=MSSM()
                kgecom_db_connection=mssm.get_old_db_connection()
                self.stdout.write(
                    self.style.SUCCESS('✅ KGeCOM MSSM DB is healthy')
                )
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f'❌ KGeCOM MSSM DB connection failed: {str(e)}')
                )
                return
            
            try:
                self.stdout.write("Checking Nexora Database...")
                # connect to Nexora PostgreSQL database
                postgres = PostGresSQl()
                nexora_connection = postgres.get_new_db_connection()
                self.stdout.write(
                    self.style.SUCCESS('✅ Nexora PostGresSQL DB is healthy')
                )
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f'❌ Nexora PostGresSQL DB connection failed: {str(e)}')
                )
                return



