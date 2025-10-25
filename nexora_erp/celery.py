from celery import Celery
import os
from dotenv import load_dotenv
load_dotenv()

production_environment = ''
if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
    production_environment = 'dev'
elif os.environ.get('PROJECT_ENVIRONMENT') == 'production':
    production_environment = 'prod'
else:
    production_environment = 'test'

os.environ.setdefault('DJANGO_SETTINGS_MODULE', f'nexora_erp.settings.{production_environment}')

app = Celery('nexora_erp')

redis_password = os.environ.get('REDIS_SERVER_PASSWORD')
vps_ip = os.environ.get('VPS_SERVER_IP')
redis_port = os.environ.get('REDIS_SERVER_PORT')

if os.environ.get('PROJECT_ENVIRONMENT')=='production':
    broker_url = f"redis://:{redis_password}@{vps_ip}:{redis_port}/2"
elif os.environ.get('PROJECT_ENVIRONMENT')=='development':
    broker_url = f"redis://:{redis_password}@{vps_ip}:{redis_port}/2"
else:
    # test environment to run on GitHub Actions
    broker_url = f"redis://{vps_ip}:{redis_port}/2"
    
app.conf.broker_url = broker_url
app.conf.result_backend = broker_url

app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')