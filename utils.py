import logging
import os
import json
import time
from datetime import datetime
from typing import Dict, Any

# Setup logging
def setup_logger(node_id: str, log_level: str = "INFO") -> logging.Logger:
    """Setup logger with consistent format"""
    logger = logging.getLogger(node_id)
    logger.setLevel(getattr(logging, log_level))
    
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        f'[{node_id}] %(levelname)s: %(message)s'
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    
    return logger

def get_timestamp() -> float:
    """Get current Unix timestamp"""
    return time.time()

def get_formatted_time(timestamp: float = None) -> str:
    """Get formatted time string from timestamp"""
    if timestamp is None:
        timestamp = time.time()
    return datetime.utcfromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3] + 'Z'

def is_expired(expiry_time: float) -> bool:
    """Check if time has expired"""
    return time.time() > expiry_time

def time_until_expiry(expiry_time: float) -> float:
    """Calculate seconds until expiry"""
    remaining = expiry_time - time.time()
    return max(0, remaining)

def should_renew_lease(expiry_time: float, renewal_threshold: int = 20) -> bool:
    """Check if lease should be renewed (when less than threshold seconds remain)"""
    return time_until_expiry(expiry_time) < renewal_threshold

# Configuration helpers
def load_config() -> Dict[str, Any]:
    """Load configuration from environment variables"""
    return {
        'node_id': os.getenv('NODE_ID'),
        'worker_id': os.getenv('WORKER_ID'),
        'priority_id': int(os.getenv('PRIORITY_ID', 0)),
        'port': int(os.getenv('PORT', 5000)),
        'master_url': os.getenv('MASTER_URL', 'http://master:5001'),
        'log_level': os.getenv('LOG_LEVEL', 'INFO'),
        'heartbeat_interval': float(os.getenv('HEARTBEAT_INTERVAL', 5)),
        'heartbeat_timeout': float(os.getenv('HEARTBEAT_TIMEOUT', 15)),
        'sync_interval': float(os.getenv('SYNC_INTERVAL', 10)),
        'lease_duration': int(os.getenv('LEASE_DURATION', 1800)),  # 30 minutes
        'lease_renewal_threshold': int(os.getenv('LEASE_RENEWAL_THRESHOLD', 20)),
    }

def to_json(obj: Dict) -> str:
    """Convert dict to JSON string"""
    return json.dumps(obj, default=str)

def from_json(json_str: str) -> Dict:
    """Parse JSON string to dict"""
    try:
        return json.loads(json_str)
    except:
        return {}

def format_lease_info(lease: Dict) -> Dict:
    """Format lease info for API response"""
    if not lease:
        return None
    
    return {
        'lease_id': lease.get('lease_id'),
        'owner_id': lease.get('owner_id'),
        'start_time': lease.get('start_time'),
        'expiry_time': lease.get('expiry_time'),
        'duration_seconds': lease.get('duration_seconds'),
        'renewal_count': lease.get('renewal_count'),
        'epoch': lease.get('epoch'),
        'is_expired': is_expired(lease.get('expiry_time', 0)),
        'time_remaining': time_until_expiry(lease.get('expiry_time', 0))
    }

def format_worker_health(health: Dict) -> Dict:
    """Format worker health for API response"""
    if not health:
        return None
    
    return {
        'worker_id': health.get('worker_id'),
        'status': health.get('status'),
        'last_heartbeat': health.get('last_heartbeat'),
        'last_heartbeat_latency': health.get('last_heartbeat_latency'),
        'consecutive_failures': health.get('consecutive_failures'),
        'time_since_last_heartbeat': time.time() - (health.get('last_heartbeat') or 0)
    }

class SystemMetrics:
    """Track system metrics"""
    def __init__(self):
        self.failovers_total = 0
        self.last_failover_time = None
        self.last_failover_reason = None
        self.sync_total = 0
        self.heartbeats_sent = 0
        self.heartbeats_received = 0
        self.heartbeats_failed = 0
        self.start_time = time.time()
    
    def get_uptime(self) -> float:
        """Get uptime in seconds"""
        return time.time() - self.start_time
    
    def record_failover(self, reason: str):
        """Record a failover event"""
        self.failovers_total += 1
        self.last_failover_time = time.time()
        self.last_failover_reason = reason
    
    def record_sync(self):
        """Record a state sync"""
        self.sync_total += 1
    
    def record_heartbeat_sent(self):
        """Record sent heartbeat"""
        self.heartbeats_sent += 1
    
    def record_heartbeat_received(self):
        """Record received heartbeat"""
        self.heartbeats_received += 1
    
    def record_heartbeat_failed(self):
        """Record failed heartbeat"""
        self.heartbeats_failed += 1
    
    def get_metrics(self) -> Dict:
        """Get all metrics"""
        return {
            'uptime_seconds': self.get_uptime(),
            'failovers_total': self.failovers_total,
            'last_failover_time': self.last_failover_time,
            'last_failover_reason': self.last_failover_reason,
            'sync_total': self.sync_total,
            'heartbeats_sent': self.heartbeats_sent,
            'heartbeats_received': self.heartbeats_received,
            'heartbeats_failed': self.heartbeats_failed,
            'heartbeat_success_rate': self.heartbeats_sent / (self.heartbeats_sent + self.heartbeats_failed) * 100 if (self.heartbeats_sent + self.heartbeats_failed) > 0 else 0
        }
