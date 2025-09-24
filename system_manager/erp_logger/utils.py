import os
import gzip
import logging
from datetime import datetime, timedelta
from pathlib import Path
from django.conf import settings

def get_log_files_info():
    """Get information about current log files"""
    logs_dir = Path(settings.BASE_DIR) / 'logs'
    log_files = []
    
    if logs_dir.exists():
        for log_file in logs_dir.glob('*.log'):
            stat = log_file.stat()
            log_files.append({
                'name': log_file.name,
                'size': f"{stat.st_size / 1024 / 1024:.2f} MB",
                'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
                'path': str(log_file),
            })
    
    return sorted(log_files, key=lambda x: x['modified'], reverse=True)

def compress_old_logs():
    """Compress log files older than 7 days"""
    logs_dir = Path(settings.BASE_DIR) / 'logs'
    compressed_count = 0
    
    if not logs_dir.exists():
        return compressed_count
    
    cutoff_date = datetime.now() - timedelta(days=7)
    
    for log_file in logs_dir.glob('*.log.*'):  # Backup files like requests.log.1
        if log_file.suffix in ['.1', '.2', '.3', '.4', '.5']:  # Rotated files
            stat = log_file.stat()
            file_date = datetime.fromtimestamp(stat.st_mtime)
            
            if file_date < cutoff_date and not str(log_file).endswith('.gz'):
                # Compress the file
                with open(log_file, 'rb') as f_in:
                    with gzip.open(f"{log_file}.gz", 'wb') as f_out:
                        f_out.writelines(f_in)
                
                # Remove original file
                log_file.unlink()
                compressed_count += 1
                
                logging.getLogger('erp.requests').info(f"Compressed old log file: {log_file}")
    
    return compressed_count

def clean_old_compressed_logs():
    """Remove compressed log files older than 30 days"""
    logs_dir = Path(settings.BASE_DIR) / 'logs'
    removed_count = 0
    
    if not logs_dir.exists():
        return removed_count
    
    cutoff_date = datetime.now() - timedelta(days=30)
    
    for gz_file in logs_dir.glob('*.gz'):
        stat = gz_file.stat()
        file_date = datetime.fromtimestamp(stat.st_mtime)
        
        if file_date < cutoff_date:
            gz_file.unlink()
            removed_count += 1
            logging.getLogger('erp.requests').info(f"Removed old compressed log: {gz_file}")
    
    return removed_count

def get_recent_errors(hours=24, max_lines=100):
    """Get recent errors from error log"""
    logs_dir = Path(settings.BASE_DIR) / 'logs'
    error_log = logs_dir / 'errors.log'
    
    if not error_log.exists():
        return []
    
    cutoff_time = datetime.now() - timedelta(hours=hours)
    recent_errors = []
    
    try:
        with open(error_log, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            
        # Get last max_lines lines
        for line in lines[-max_lines:]:
            if line.strip():
                recent_errors.append(line.strip())
                
    except Exception as e:
        logging.getLogger('erp.errors').error(f"Error reading error log: {e}")
    
    return recent_errors

# Custom logging functions for manual use (if needed)
def log_business_event(event_name, details=None):
    """Log important business events"""
    logger = logging.getLogger('erp.requests')
    
    log_message = f"BUSINESS EVENT: {event_name}"
    if details:
        log_message += f" | {details}"
    
    logger.info(log_message, extra={
        'event_type': 'business',
        'event_name': event_name,
        'details': details,
    })

def log_security_event(event_name, details=None, severity='WARNING'):
    """Log security-related events"""
    logger = logging.getLogger('erp.auth')
    
    log_message = f"SECURITY EVENT: {event_name}"
    if details:
        log_message += f" | {details}"
    
    log_level = getattr(logging, severity.upper(), logging.WARNING)
    logger.log(log_level, log_message, extra={
        'event_type': 'security',
        'event_name': event_name,
        'details': details,
        'severity': severity,
    })

def log_system_event(event_name, details=None):
    """Log system events"""
    logger = logging.getLogger('django')
    
    log_message = f"SYSTEM EVENT: {event_name}"
    if details:
        log_message += f" | {details}"
    
    logger.info(log_message, extra={
        'event_type': 'system',
        'event_name': event_name,
        'details': details,
    })