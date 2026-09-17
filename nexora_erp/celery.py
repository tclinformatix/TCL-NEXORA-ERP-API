from celery import Celery
import os
from dotenv import load_dotenv
load_dotenv()

# Must mirror manage.py, or the worker reads a different database than the web app.
production_environment = {
    'development': 'dev',
    'production': 'prod',
    'test': 'test',
    'true_test': 'true_test',
}.get(os.environ.get('PROJECT_ENVIRONMENT'), 'dev')

os.environ.setdefault('DJANGO_SETTINGS_MODULE', f'nexora_erp.settings.{production_environment}')

app = Celery('nexora_erp')

redis_password = os.environ.get('REDIS_SERVER_PASSWORD')
vps_ip = os.environ.get('VPS_SERVER_IP')
redis_port = os.environ.get('REDIS_SERVER_PORT')

broker_url = f"redis://:{redis_password}@{vps_ip}:{redis_port}/2"
    
app.conf.broker_url = broker_url
app.conf.result_backend = broker_url

app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')