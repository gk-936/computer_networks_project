#!/usr/bin/env python3
"""
Worker Node - Executes workload, sends heartbeats, participates in leader election
"""

import threading
import time
import requests
import os
from flask import Flask, request, jsonify
from database import Database
from utils import setup_logger, get_timestamp, load_config, is_expired, format_lease_info, format_worker_health, SystemMetrics, get_formatted_time, to_json

# Configuration
config = load_config()
worker_id = int(config.get('worker_id', 0))
priority_id = config.get('priority_id', 0)
master_url = config.get('master_url', 'http://master:5001')
logger = setup_logger(f'WORKER{worker_id}', config['log_level'])
db = Database()
metrics = SystemMetrics()
app = Flask(__name__)

# Global state
worker_state = {
    'role': 'JOINING',  # JOINING, STANDBY, ACTIVE, COORDINATOR, FAILED
    'master_reachable': False,
    'master_consecutive_failures': 0,
    'master_last_contact': None,
    'holds_lease': False,
    'lease_owner': None,
    'lease_token': None,
    'lease_expiry': None,
    'local_epoch': 0,
    'election_epoch': 0,
    'execution_halted': False,
    'workload_requests': 0,
    'workload_errors': 0
}

# REST API Endpoints

@app.route('/state', methods=['GET'])
def get_state():
    """Get complete worker state"""
    try:
        return jsonify({
            'worker_id': worker_id,
            'role': worker_state.get('role', 'UNKNOWN'),
            'has_lease': worker_state.get('holds_lease', False),
            'lease_token': worker_state.get('lease_token', '')[:8] + '...' if worker_state.get('lease_token') else None,
            'lease_owner': worker_state.get('lease_owner'),
            'workload_count': worker_state.get('workload_requests', 0),
            'master_reachable': worker_state.get('master_reachable', False),
            'master_consecutive_failures': worker_state.get('master_consecutive_failures', 0),
            'execution_halted': worker_state.get('execution_halted', False)
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/status', methods=['GET'])
def status():
    """Get worker status"""
    health = db.get_worker_health(worker_id)
    
    return jsonify({
        'node': f'worker{worker_id}',
        'worker_id': worker_id,
        'role': worker_state['role'],
        'master_reachable': worker_state['master_reachable'],
        'holds_lease': worker_state['holds_lease'],
        'lease_owner': worker_state['lease_owner'],
        'uptime_seconds': metrics.get_uptime(),
        'workload_requests': worker_state['workload_requests'],
        'workload_errors': worker_state['workload_errors'],
        'timestamp': get_timestamp(),
        'formatted_time': get_formatted_time()
    }), 200

@app.route('/', methods=['GET'])
def home():
    """Home page showing worker status - accessible via browser"""
    is_active = worker_state.get('holds_lease', False)
    role = worker_state.get('role', 'UNKNOWN')
    lease_owner = worker_state.get('lease_owner')
    master_reachable = worker_state.get('master_reachable', False)
    workload_count = worker_state.get('workload_requests', 0)
    
    # Determine status color and message
    if is_active and role == 'ACTIVE':
        status_color = '#28a745'  # Green
        status_text = 'ACTIVE - Processing Workload'
        status_icon = '✓'
    elif role == 'COORDINATOR':
        status_color = '#ffc107'  # Yellow
        status_text = 'COORDINATOR - Master Down'
        status_icon = '⚠'
    elif role == 'STANDBY':
        status_color = '#6c757d'  # Gray
        status_text = 'STANDBY - Waiting'
        status_icon = '○'
    else:
        status_color = '#17a2b8'  # Blue
        status_text = f'{role}'
        status_icon = '◎'
    
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Worker {worker_id} - HA System</title>
        <meta http-equiv="refresh" content="2">
        <style>
            body {{
                font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                margin: 0;
                padding: 20px;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
            }}
            .container {{
                background: white;
                border-radius: 15px;
                box-shadow: 0 10px 40px rgba(0,0,0,0.3);
                padding: 40px;
                max-width: 600px;
                width: 100%;
            }}
            .header {{
                text-align: center;
                margin-bottom: 30px;
            }}
            .worker-badge {{
                background: #667eea;
                color: white;
                padding: 10px 20px;
                border-radius: 25px;
                display: inline-block;
                font-size: 1.2em;
                font-weight: bold;
                margin-bottom: 10px;
            }}
            .status-box {{
                background: {status_color};
                color: white;
                padding: 25px;
                border-radius: 10px;
                text-align: center;
                margin: 20px 0;
                font-size: 1.5em;
                font-weight: bold;
            }}
            .status-icon {{
                font-size: 2em;
                display: block;
                margin-bottom: 10px;
            }}
            .info-grid {{
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 15px;
                margin-top: 20px;
            }}
            .info-card {{
                background: #f8f9fa;
                padding: 15px;
                border-radius: 8px;
                border-left: 4px solid #667eea;
            }}
            .info-label {{
                font-size: 0.85em;
                color: #6c757d;
                margin-bottom: 5px;
            }}
            .info-value {{
                font-size: 1.3em;
                font-weight: bold;
                color: #333;
            }}
            .footer {{
                text-align: center;
                margin-top: 20px;
                color: #6c757d;
                font-size: 0.9em;
            }}
            .pulse {{
                animation: pulse 2s infinite;
            }}
            @keyframes pulse {{
                0%, 100% {{ opacity: 1; }}
                50% {{ opacity: 0.7; }}
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="worker-badge">WORKER {worker_id}</div>
                <h1 style="margin: 10px 0; color: #333;">High Availability System</h1>
            </div>
            
            <div class="status-box {'pulse' if is_active else ''}">
                <span class="status-icon">{status_icon}</span>
                {status_text}
            </div>
            
            <div class="info-grid">
                <div class="info-card">
                    <div class="info-label">Worker ID</div>
                    <div class="info-value">{worker_id}</div>
                </div>
                <div class="info-card">
                    <div class="info-label">Current Role</div>
                    <div class="info-value">{role}</div>
                </div>
                <div class="info-card">
                    <div class="info-label">Lease Holder</div>
                    <div class="info-value">{'Worker ' + str(lease_owner) if lease_owner else 'None'}</div>
                </div>
                <div class="info-card">
                    <div class="info-label">Master Status</div>
                    <div class="info-value">{'✓ Online' if master_reachable else '✗ Offline'}</div>
                </div>
                <div class="info-card">
                    <div class="info-label">Workload Count</div>
                    <div class="info-value">{workload_count}</div>
                </div>
                <div class="info-card">
                    <div class="info-label">Uptime</div>
                    <div class="info-value">{int(metrics.get_uptime())}s</div>
                </div>
            </div>
            
            <div class="footer">
                Auto-refreshes every 2 seconds<br>
                Time: {get_formatted_time()}
            </div>
        </div>
    </body>
    </html>
    """
    return html

@app.route('/master_heartbeat', methods=['POST'])
def master_heartbeat():
    """Receive heartbeat from master"""
    data = request.get_json()
    timestamp = data.get('timestamp')
    lease_owner = data.get('lease_owner')
    
    if timestamp is not None:
        worker_state['master_last_contact'] = get_timestamp()
        worker_state['master_reachable'] = True
        worker_state['master_consecutive_failures'] = 0
        worker_state['lease_owner'] = lease_owner
        logger.debug(f"Received master heartbeat, lease owner: {lease_owner}")
    
    return jsonify({'ack': True}), 200

@app.route('/lease_update', methods=['POST'])
def lease_update():
    """Receive lease assignment from master"""
    data = request.get_json()
    owner_id = data.get('owner_id')
    start_time = data.get('start_time')
    expiry_time = data.get('expiry_time')
    epoch = data.get('epoch')
    token = data.get('token')  # New: receive token
    
    worker_state['lease_owner'] = owner_id
    worker_state['lease_expiry'] = expiry_time
    worker_state['local_epoch'] = epoch
    worker_state['lease_token'] = token  # Store token
    worker_state['execution_halted'] = False  # Reset halt flag on new assignment
    
    if owner_id == worker_id:
        logger.info(f"Received lease assignment with token {token[:8] if token else 'NONE'}...")
        worker_state['holds_lease'] = True
        worker_state['role'] = 'ACTIVE'
    else:
        logger.info(f"Lease assigned to worker{owner_id}, transitioning to STANDBY")
        worker_state['holds_lease'] = False
        worker_state['role'] = 'STANDBY'
    
    return jsonify({'lease_accepted': True}), 200

@app.route('/sync_state', methods=['POST'])
def sync_state():
    """Receive state sync from master"""
    data = request.get_json()
    epoch = data.get('epoch')
    active_lease = data.get('active_lease')
    
    # Update local state
    if epoch and epoch >= worker_state['local_epoch']:
        worker_state['local_epoch'] = epoch
        
        if active_lease:
            worker_state['lease_owner'] = active_lease.get('owner_id')
            worker_state['lease_expiry'] = active_lease.get('expiry_time')
        
        logger.debug(f"Synced state from master, new epoch: {epoch}")
    
    return jsonify({'state_applied': True}), 200

@app.route('/coordinate_heartbeat', methods=['POST'])
def coordinate_heartbeat():
    """Receive heartbeat from temporary coordinator (during master failure)"""
    data = request.get_json()
    timestamp = data.get('timestamp')
    coordinator_id = data.get('coordinator_id')
    
    if timestamp:
        logger.debug(f"Received coordinator heartbeat from worker{coordinator_id}")
    
    return jsonify({'ack': True}), 200

@app.route('/execute_workload', methods=['POST'])
def execute_workload():
    """Execute workload - validate token before execution"""
    if not worker_state['holds_lease']:
        return jsonify({'error': 'Worker does not hold lease'}), 403
    
    # Validate token before executing
    token = request.headers.get('X-Lease-Token')
    if not token or token != worker_state.get('lease_token'):
        logger.warning("Workload request with invalid token - rejecting")
        return jsonify({'error': 'Invalid lease token'}), 403
    
    if worker_state.get('execution_halted'):
        return jsonify({'error': 'Execution halted due to lease conflict'}), 403
    
    worker_state['workload_requests'] += 1
    return jsonify({
        'status': 'OK',
        'worker_id': worker_id,
        'request_id': worker_state['workload_requests'],
        'timestamp': get_timestamp()
    }), 200

# Background tasks

def send_heartbeats():
    """Periodically send heartbeat to master"""
    heartbeat_interval = config['heartbeat_interval']
    
    while True:
        try:
            if worker_state['role'] != 'FAILED':
                payload = {
                    'worker_id': worker_id,
                    'timestamp': get_timestamp(),
                    'local_time': get_formatted_time(),
                    'state_version': worker_state['local_epoch']
                }
                
                heartbeat_url = f"{master_url}/heartbeat"
                try:
                    response = requests.post(heartbeat_url, json=payload, timeout=10)
                    if response.status_code == 200:
                        data = response.json()
                        worker_state['master_reachable'] = True
                        worker_state['master_consecutive_failures'] = 0
                        worker_state['lease_owner'] = data.get('lease_owner')
                        logger.debug(f"Heartbeat sent, lease owner: {data.get('lease_owner')}")
                        metrics.record_heartbeat_sent()
                    else:
                        raise Exception(f"HTTP {response.status_code}")
                except Exception as e:
                    worker_state['master_consecutive_failures'] += 1
                    worker_state['master_reachable'] = False
                    logger.warning(f"Heartbeat failed (attempt {worker_state['master_consecutive_failures']}): {e}")
                    metrics.record_heartbeat_failed()
                    
                    # Check if master is dead
                    if worker_state['master_consecutive_failures'] >= 3:
                        check_master_failure()
            
            time.sleep(heartbeat_interval)
        except Exception as e:
            logger.error(f"Error in send_heartbeats: {e}")
            time.sleep(heartbeat_interval)

def check_master_failure():
    """Check if master has failed and trigger leader election"""
    detection_timeout = config['heartbeat_timeout']
    current_time = get_timestamp()
    last_contact = worker_state['master_last_contact'] or worker_state.get('creation_time', current_time)
    
    time_since_contact = current_time - last_contact
    
    if time_since_contact > detection_timeout and worker_state['role'] != 'COORDINATOR':
        logger.error(f"Master failure detected - no contact for {detection_timeout} seconds")
        initiate_fallback_election()

def initiate_fallback_election():
    """Initiate fallback leader election when master fails"""
    if worker_state['role'] == 'COORDINATOR':
        return  # Already coordinator
    
    worker_state['election_epoch'] += 1
    logger.info(f"Initiating fallback leader election (epoch: {worker_state['election_epoch']})")
    
    # Determine elected coordinator (deterministic by priority)
    candidates = [
        {'id': 1, 'priority': 100},
        {'id': 2, 'priority': 50}
    ]
    
    elected_coordinator = max(candidates, key=lambda x: x['priority'])['id']
    logger.info(f"Elected worker{elected_coordinator} as temporary coordinator (priority-based selection)")
    
    if elected_coordinator == worker_id:
        become_coordinator()
    else:
        acknowledge_coordinator(elected_coordinator)

def become_coordinator():
    """Transition to temporary coordinator role"""
    logger.info(f"Transitioning to COORDINATOR role")
    worker_state['role'] = 'COORDINATOR'
    
    # Continue executing workload (was active before master failure)
    if worker_state['holds_lease']:
        logger.info("Maintaining active role as temporary coordinator")
    
    # Start sending coordinator heartbeats to other worker
    send_coordinator_heartbeats()

def acknowledge_coordinator(coordinator_id: int):
    """Acknowledge another worker as temporary coordinator"""
    logger.info(f"Acknowledging worker{coordinator_id} as temporary coordinator")
    worker_state['role'] = 'WAITING_FOR_COORDINATOR'
    
    # Stop own coordination attempts
    if worker_state['holds_lease']:
        logger.warning("Stopping workload execution, yielding to coordinator")
        worker_state['holds_lease'] = False
        worker_state['role'] = 'STANDBY'

def send_coordinator_heartbeats():
    """Send heartbeats to other worker when acting as coordinator"""
    coordinator_interval = 5  # Same as normal heartbeat
    
    while worker_state['role'] == 'COORDINATOR':
        try:
            # Find other worker ID
            other_worker_id = 2 if worker_id == 1 else 1
            other_worker_port = 5003 if worker_id == 1 else 5002
            
            payload = {
                'timestamp': get_timestamp(),
                'coordinator_id': worker_id,
                'election_epoch': worker_state['election_epoch']
            }
            
            try:
                response = requests.post(
                    f"http://worker{other_worker_id}:{other_worker_port}/coordinate_heartbeat",
                    json=payload,
                    timeout=5
                )
                logger.debug(f"Sent coordinator heartbeat to worker{other_worker_id}")
            except Exception as e:
                logger.debug(f"Failed to send coordinator heartbeat: {e}")
            
            time.sleep(coordinator_interval)
        except Exception as e:
            logger.error(f"Error in send_coordinator_heartbeats: {e}")
            time.sleep(coordinator_interval)

def verify_lease_ownership():
    """Periodically verify lease ownership and token validity with master"""
    sync_interval = config['sync_interval']
    
    while True:
        try:
            if worker_state['role'] == 'ACTIVE' and worker_state['holds_lease']:
                # Verify lease with master
                try:
                    response = requests.get(f"{master_url}/lease", timeout=5)
                    if response.status_code == 200:
                        lease_data = response.json()
                        master_owner = lease_data.get('owner_id')
                        master_token = lease_data.get('token')
                        my_token = worker_state.get('lease_token')
                        
                        # Check for conflicts
                        if master_owner != worker_id:
                            # CONFLICT: Different owner
                            handle_lease_conflict(
                                f"Master says worker{master_owner} owns lease, but I think I own it"
                            )
                        elif master_token != my_token:
                            # CONFLICT: Token mismatch
                            handle_lease_conflict(
                                f"Token mismatch - expected {my_token[:8] if my_token else 'None'}..., "
                                f"got {master_token[:8] if master_token else 'None'}..."
                            )
                        else:
                            logger.debug(f"Lease ownership verified - token match")
                    else:
                        logger.warning(f"Failed to verify lease: HTTP {response.status_code}")
                except Exception as e:
                    logger.debug(f"Failed to verify lease: {e}")
            
            time.sleep(sync_interval)
        except Exception as e:
            logger.error(f"Error in verify_lease_ownership: {e}")
            time.sleep(sync_interval)

def handle_lease_conflict(conflict_reason: str):
    """Formally handle detected lease conflict"""
    logger.error(f"LEASE CONFLICT DETECTED: {conflict_reason}")
    logger.error(f"Worker{worker_id} - Stopping execution and accepting master authority")
    
    # Step 1: Stop all execution immediately
    worker_state['execution_halted'] = True
    worker_state['holds_lease'] = False
    worker_state['role'] = 'STANDBY'
    
    # Step 2: Clear invalid lease token
    old_token = worker_state.get('lease_token')
    worker_state['lease_token'] = None
    
    # Step 3: Log the conflict for audit trail
    db.log_failure(
        'LEASE_CONFLICT',
        f'worker{worker_id}',
        f"Conflict reason: {conflict_reason}\n"
        f"Old token: {old_token[:8] if old_token else 'None'}...\n"
        f"Resolution: Halted execution and accepted master authority"
    )
    
    # Step 4: Wait for master to assign new state
    logger.info(f"Waiting for master to assign new lease state...")

def execute_workload_loop():
    """Simulate workload execution - verify token on each execution"""
    while True:
        try:
            if worker_state['holds_lease'] and worker_state['role'] in ['ACTIVE', 'COORDINATOR'] and not worker_state.get('execution_halted'):
                # Double-check token validity before executing
                my_token = worker_state.get('lease_token')
                try:
                    response = requests.get(f"{master_url}/lease", timeout=5)
                    if response.status_code == 200:
                        lease_data = response.json()
                        if lease_data.get('token') == my_token:
                            worker_state['workload_requests'] += 1
                            logger.info(f"Workload executing: request_id={worker_state['workload_requests']}, role={worker_state['role']}")
                            time.sleep(3)  # Simulate work
                        else:
                            logger.warning("Token mismatch during workload execution")
                            handle_lease_conflict("Token became invalid during execution")
                            time.sleep(1)
                    else:
                        logger.warning(f"Cannot verify token - master response {response.status_code}")
                        time.sleep(1)
                except Exception as e:
                    logger.debug(f"Cannot verify token before execution: {e}")
                    time.sleep(1)
            else:
                time.sleep(1)
        except Exception as e:
            logger.error(f"Error in workload execution: {e}")
            worker_state['workload_errors'] += 1
            time.sleep(1)

def initialize_worker():
    """Initialize worker on startup"""
    logger.info(f"Initializing worker with ID={worker_id}, priority={priority_id}")
    
    # Request state from master
    try:
        response = requests.get(f"{master_url}/status", timeout=5)
        if response.status_code == 200:
            logger.info("Connected to master, transitioning to STANDBY")
            worker_state['role'] = 'STANDBY'
            worker_state['master_reachable'] = True
            worker_state['master_last_contact'] = get_timestamp()
    except Exception as e:
        logger.warning(f"Could not reach master on startup: {e}")

# Main
if __name__ == '__main__':
    logger.info(f"Starting Worker {worker_id} on port {config['port']}")
    
    # Initialize
    worker_state['creation_time'] = get_timestamp()
    initialize_worker()
    
    # Start background threads
    heartbeat_thread = threading.Thread(target=send_heartbeats, daemon=True)
    verify_thread = threading.Thread(target=verify_lease_ownership, daemon=True)
    workload_thread = threading.Thread(target=execute_workload_loop, daemon=True)
    
    heartbeat_thread.start()
    verify_thread.start()
    workload_thread.start()
    
    # Start Flask app
    try:
        app.run(host='0.0.0.0', port=config['port'], debug=False, threaded=True)
    except KeyboardInterrupt:
        logger.info(f"Worker{worker_id} shutting down...")
