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
    'staging': 'staging',
}.get(os.environ.get('PROJECT_ENVIRONMENT'), 'dev')

os.environ.setdefault('DJANGO_SETTINGS_MODULE', f'nexora_erp.settings.{production_environment}')

app = Celery('nexora_erp')

# Broker and result backend come from CELERY_BROKER_URL / CELERY_RESULT_BACKEND
# in the settings module, so the worker and the web app always agree.
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')