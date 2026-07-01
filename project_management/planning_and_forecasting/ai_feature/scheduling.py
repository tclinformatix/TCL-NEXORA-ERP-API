"""
Phase 10 · Chunk 6 — recommended Celery-beat cadence for the AI loop.

The AI pipeline is fully async (SDD §6.7). ``DEFAULT_AI_BEAT_SCHEDULE`` documents the
recommended periodic tasks; wire these into ``django_celery_beat`` (CrontabSchedule +
PeriodicTask) at deploy time — the same DB-scheduler the Phase-9 reporting schedules
use. Tasks are idempotent, so cadence is a tuning choice, not a correctness one.
``scope_refs`` must be supplied per deployment (the scopes to forecast).
"""

# task path → human cadence note. Build the actual beat entries at deploy time.
DEFAULT_AI_BEAT_SCHEDULE = {
    'ai-build-features-daily': {
        'task': 'project_management.planning_and_forecasting.tasks.build_features_for_active_sets_task',
        'cron': '0 1 * * *',   # 01:00 daily — refresh the feature store
        'note': 'Auto-collect feature vectors for all active feature sets.',
    },
    'ai-batch-predict-daily': {
        'task': 'project_management.planning_and_forecasting.tasks.batch_predict_task',
        'cron': '30 1 * * *',  # 01:30 daily — after features are fresh
        'note': 'Run every target for the configured scopes (chains rule eval).',
    },
    'ai-evaluate-accuracy-weekly': {
        'task': 'project_management.planning_and_forecasting.tasks.evaluate_accuracy_task',
        'cron': '0 2 * * 1',   # 02:00 Monday — backtest against materialised actuals
        'note': 'Score predictions whose FeatureVector now carries a label; drift check.',
    },
}
