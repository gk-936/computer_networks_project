#!/usr/bin/env python3
"""
Master Node - Coordinates cluster, maintains leases, tracks worker health
"""

import threading
import time
import requests
from flask import Flask, request, jsonify
from database import Database
from utils import setup_logger, get_timestamp, load_config, is_expired, should_renew_lease, format_lease_info, format_worker_health, SystemMetrics, get_formatted_time, to_json

# Configuration
config = load_config()
logger = setup_logger('MASTER', config['log_level'])
db = Database()
metrics = SystemMetrics()
app = Flask(__name__)

# Global state
cluster_state = {
    'status': 'INITIALIZING',
    'active_lease': None,
    'workers': {
        1: {'id': 1, 'status': 'UNKNOWN', 'priority': 100},
        2: {'id': 2, 'status': 'UNKNOWN', 'priority': 50}
    },
    'epoch': 1,
    'last_sync': None,
    'isolation_counter': 0
}

# REST API Endpoints

@app.route('/status', methods=['GET'])
def status():
    """Get master status"""
    lease = db.get_current_lease()
    workers_health = db.get_all_workers_health()
    
    return jsonify({
        'node': 'master',
        'status': cluster_state['status'],
        'uptime_seconds': metrics.get_uptime(),
        'cluster_epoch': cluster_state['epoch'],
        'active_lease': format_lease_info(lease),
        'workers_health': [format_worker_health(h) for h in workers_health],
        'timestamp': get_timestamp(),
        'formatted_time': get_formatted_time()
    }), 200

@app.route('/heartbeat', methods=['POST'])
def heartbeat():
    """Receive heartbeat from worker"""
    data = request.get_json()
    worker_id = data.get('worker_id')
    timestamp = data.get('timestamp')
    
    if not worker_id or not timestamp:
        return jsonify({'error': 'Missing worker_id or timestamp'}), 400
    
    now = get_timestamp()
    latency_ms = (now - timestamp) * 1000
    
    # Update worker health
    db.update_worker_health(worker_id, 'HEALTHY', now, latency_ms)
    logger.debug(f"Received heartbeat from worker{worker_id}, latency={latency_ms:.1f}ms")
    metrics.record_heartbeat_received()
    
    # Get current lease info
    lease = db.get_current_lease()
    lease_status = 'active' if lease and lease.get('owner_id') == worker_id else 'standby'
    
    return jsonify({
        'ack': True,
        'timestamp': now,
        'lease_status': lease_status,
        'lease_owner': lease.get('owner_id') if lease else None,
        'master_epoch': cluster_state['epoch']
    }), 200

@app.route('/lease', methods=['GET'])
def get_lease():
    """Get current active lease with token"""
    lease = db.get_current_lease()
    if lease:
        return jsonify({
            'lease_id': lease.get('lease_id'),
            'owner_id': lease.get('owner_id'),
            'token': lease.get('token'),
            'expires_in': lease.get('expiry_time') - time.time(),
            'epoch': lease.get('epoch')
        }), 200
    else:
        return jsonify({'error': 'No active lease'}), 404

@app.route('/master_heartbeat', methods=['POST'])
def master_heartbeat():
    """Send master heartbeat to workers"""
    data = request.get_json()
    # Workers will call this endpoint - they just need to know master is alive
    return jsonify({'ack': True, 'timestamp': get_timestamp()}), 200

@app.route('/sync_state', methods=['POST'])
def sync_state():
    """Receive state sync acknowledgment from worker"""
    data = request.get_json()
    worker_id = data.get('worker_id')
    state_applied = data.get('state_applied', False)
    
    if state_applied:
        logger.debug(f"Worker{worker_id} synced state, epoch={cluster_state['epoch']}")
    
    return jsonify({'ack': True}), 200

@app.route('/lease_update', methods=['POST'])
def lease_update():
    """Receive lease update acknowledgment from worker"""
    data = request.get_json()
    worker_id = data.get('worker_id')
    lease_accepted = data.get('lease_accepted', False)
    
    if lease_accepted:
        logger.info(f"Worker{worker_id} accepted lease assignment")
    
    return jsonify({'ack': True}), 200

# Background tasks

def check_worker_health():
    """Periodically check worker health and detect failures"""
    detection_timeout = config['heartbeat_timeout']
    
    while True:
        try:
            now = get_timestamp()
            workers_health = db.get_all_workers_health()
            
            for health in workers_health:
                if not health:
                    continue
                
                worker_id = health.get('worker_id')
                last_heartbeat = health.get('last_heartbeat')
                status = health.get('status')
                
                if last_heartbeat is None:
                    continue
                
                time_since_heartbeat = now - last_heartbeat
                
                if time_since_heartbeat > detection_timeout:
                    if status != 'FAILED':
                        logger.error(f"Worker{worker_id} failed - no heartbeat for {detection_timeout} seconds")
                        db.update_worker_health(worker_id, 'FAILED')
                        db.log_failure('WORKER_FAILURE', f'worker{worker_id}', 
                                      f'No heartbeat for {detection_timeout}s')
                        
                        # Trigger failover if this worker owned lease
                        trigger_failover(worker_id)
                else:
                    if status != 'HEALTHY':
                        db.update_worker_health(worker_id, 'HEALTHY')
                        logger.info(f"Worker{worker_id} recovered")
            
            time.sleep(2)  # Check every 2 seconds
        except Exception as e:
            logger.error(f"Error in health check: {e}")
            time.sleep(2)

def trigger_failover(failed_worker_id: int):
    """Handle worker failure and reassign lease"""
    lease = db.get_current_lease()
    
    if lease and lease.get('owner_id') == failed_worker_id:
        logger.info(f"Revoking lease from failed worker{failed_worker_id}")
        db.revoke_lease(lease.get('lease_id'))
        
        # Find healthy worker to assign lease to
        healthy_worker = None
        for worker_id in [1, 2]:
            if worker_id != failed_worker_id:
                health = db.get_worker_health(worker_id)
                if health and health.get('status') == 'HEALTHY':
                    healthy_worker = worker_id
                    break
        
        if healthy_worker:
            logger.info(f"Assigning lease to worker{healthy_worker}")
            db.assign_lease_to_worker(healthy_worker)
            cluster_state['epoch'] += 1
            metrics.record_failover(f'worker{failed_worker_id} failure')
            
            # Notify new owner
            notify_worker_of_lease(healthy_worker)
        else:
            logger.warning("No healthy worker available for lease assignment")
            cluster_state['status'] = 'DEGRADED'

def notify_worker_of_lease(worker_id: int):
    """Notify worker of lease assignment"""
    lease = db.get_current_lease()
    if not lease or lease.get('owner_id') != worker_id:
        return
    
    # Determine worker URL
    worker_url = f"http://worker{worker_id}:5002/lease_update" if worker_id == 1 else f"http://worker{worker_id}:5003/lease_update"
    
    try:
        response = requests.post(worker_url, json={
            'owner_id': worker_id,
            'start_time': lease.get('start_time'),
            'expiry_time': lease.get('expiry_time'),
            'token': lease.get('token'),
            'epoch': lease.get('epoch')
        }, timeout=5)
        logger.debug(f"Notified worker{worker_id} of lease with token: {response.status_code}")
    except Exception as e:
        logger.warning(f"Failed to notify worker{worker_id} of lease: {e}")

def send_heartbeats_to_workers():
    """Master sends heartbeats to all workers every 5 seconds"""
    while True:
        try:
            # Get current lease info
            current_lease = db.get_current_lease()
            lease_owner = current_lease['owner_id'] if current_lease else None
            
            # Send heartbeat to each worker
            for worker_id in [1, 2]:
                worker_port = 5002 if worker_id == 1 else 5003
                worker_url = f"http://worker{worker_id}:{worker_port}/master_heartbeat"
                
                try:
                    response = requests.post(
                        worker_url,
                        json={
                            'timestamp': time.time(),
                            'lease_owner': lease_owner,
                            'epoch': cluster_state.get('epoch', 0)
                        },
                        timeout=5
                    )
                    if response.status_code == 200:
                        logger.debug(f"Sent heartbeat to worker{worker_id}")
                    else:
                        logger.warning(f"Worker{worker_id} responded with {response.status_code}")
                except Exception as e:
                    logger.debug(f"Failed to send heartbeat to worker{worker_id}: {e}")
            
            time.sleep(5)  # Send heartbeat every 5 seconds
            
        except Exception as e:
            logger.error(f"Heartbeat thread error: {e}")
            time.sleep(5)

def renew_leases():
    """Periodically renew leases"""
    lease_duration = config['lease_duration']
    renewal_threshold = config['lease_renewal_threshold']
    
    while True:
        try:
            lease = db.get_current_lease()
            
            if lease:
                time_remaining = lease.get('expiry_time') - get_timestamp()
                
                if time_remaining < renewal_threshold:
                    logger.debug(f"Renewing lease, {time_remaining:.1f}s remaining")
                    db.renew_lease(lease.get('lease_id'), lease_duration)
                    cluster_state['epoch'] += 1
                    
                    # Notify owner of renewal
                    owner_id = lease.get('owner_id')
                    if owner_id:
                        notify_worker_of_lease(owner_id)
            
            time.sleep(5)  # Renew every 5 seconds
        except Exception as e:
            logger.error(f"Error in lease renewal: {e}")
            time.sleep(5)

def sync_state_to_workers():
    """Periodically sync state to all workers"""
    sync_interval = config['sync_interval']
    
    while True:
        try:
            lease = db.get_current_lease()
            workers_health = db.get_all_workers_health()
            
            sync_data = {
                'timestamp': get_timestamp(),
                'state_version': cluster_state['epoch'],
                'epoch': cluster_state['epoch'],
                'active_lease': format_lease_info(lease),
                'worker_health': [format_worker_health(h) for h in workers_health],
                'cluster_state': cluster_state['status']
            }
            
            for worker_id in [1, 2]:
                worker_url = f"http://worker{worker_id}:{5001+worker_id}/sync_state"
                try:
                    requests.post(worker_url, json=sync_data, timeout=5)
                    logger.debug(f"Synced state to worker{worker_id}")
                except Exception as e:
                    logger.debug(f"Failed to sync state to worker{worker_id}: {e}")
            
            metrics.record_sync()
            cluster_state['last_sync'] = get_timestamp()
            time.sleep(sync_interval)
        except Exception as e:
            logger.error(f"Error in state sync: {e}")
            time.sleep(sync_interval)

def initialize_cluster():
    """Initialize cluster on startup"""
    logger.info("Initializing cluster...")
    
    # Initialize worker health
    for worker_id in [1, 2]:
        db.update_worker_health(worker_id, 'UNKNOWN')
    
    # Assign initial lease to Worker 1 (highest priority)
    lease = db.get_current_lease()
    if not lease:
        db.create_lease(owner_id=1)
        logger.info("Assigned initial lease to worker1 (priority: 100)")
    
    cluster_state['status'] = 'ACTIVE'
    logger.info("Cluster initialization complete")

# Main
if __name__ == '__main__':
    logger.info(f"Starting Master Node on port {config['port']}")
    
    # Initialize
    initialize_cluster()
    
    # Start background threads
    health_thread = threading.Thread(target=check_worker_health, daemon=True)
    renewal_thread = threading.Thread(target=renew_leases, daemon=True)
    sync_thread = threading.Thread(target=sync_state_to_workers, daemon=True)
    heartbeat_thread = threading.Thread(target=send_heartbeats_to_workers, daemon=True)
    
    health_thread.start()
    renewal_thread.start()
    sync_thread.start()
    heartbeat_thread.start()
    
    # Start Flask app
    try:
        app.run(host='0.0.0.0', port=config['port'], debug=False, threaded=True)
    except KeyboardInterrupt:
        logger.info("Master shutting down...")
