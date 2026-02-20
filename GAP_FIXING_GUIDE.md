# Gap Fixing Implementation Guide

This document provides exact code changes needed to align implementation with documentation.

---

## Issue 1: Master-to-Worker Heartbeats

**Current State**: Master doesn't actively send heartbeats to workers

**Fix**: Add background thread to master.py

**Changes Required**:

### File: master.py

**Add import** (line after other imports):
```python
from threading import Thread
import time
```

**Add new method** (after renew_leases method, around line 240):
```python
def send_heartbeats_to_workers(self):
    """Master sends heartbeats to all workers every 5 seconds"""
    logger = self.logger
    while True:
        try:
            # Get current lease info
            current_lease = db.get_current_lease()
            lease_owner = current_lease['owner_id'] if current_lease else None
            
            # Send heartbeat to each worker
            for worker_id in [1, 2]:
                worker_port = 5001 + worker_id
                worker_url = f"http://worker{worker_id}:{worker_port}/master_heartbeat"
                
                try:
                    response = requests.post(
                        worker_url,
                        json={
                            'timestamp': time.time(),
                            'lease_owner': lease_owner,
                            'epoch': self.cluster_state.get('epoch', 0)
                        },
                        timeout=5
                    )
                    if response.status_code == 200:
                        logger.info(f"[master] Sent heartbeat to worker{worker_id}")
                    else:
                        logger.warning(f"[master] Worker{worker_id} respond with {response.status_code}")
                except Exception as e:
                    logger.warning(f"[master] Failed to send heartbeat to worker{worker_id}: {e}")
            
            time.sleep(5)  # Send heartbeat every 5 seconds
            
        except Exception as e:
            logger.error(f"[master] Heartbeat thread error: {e}")
            time.sleep(5)
```

**Start the thread** (in initialize_cluster method, after other thread starts, around line 75):
```python
# Start background threads
heartbeat_thread = Thread(target=self.send_heartbeats_to_workers, daemon=True)
heartbeat_thread.start()
```

**Severity of Fix**: MEDIUM  
**Risk**: LOW (no breaking changes)  
**Testing**: Run docker-compose up and verify master logs show "Sent heartbeat to worker" messages

---

## Issue 2: Fencing Tokens

**Current State**: No token generation or validation

**Fix**: Add token system to database and API calls

**Changes Required**:

### File: database.py

**Modify create_lease method** (lines 78-95, ADD token generation):

```python
def create_lease(self, owner_id, lease_duration=30):
    """Create initial lease with unique token"""
    import secrets
    import hashlib
    
    # Generate unique fencing token
    token = secrets.token_hex(32)  # 64-character random hex
    
    now = time.time()
    expiry_time = now + lease_duration
    
    query = """
        INSERT INTO leases (owner_id, created_at, expiry_time, token, status)
        VALUES (?, ?, ?, ?, 'ACTIVE')
    """
    
    self.conn.execute(query, (owner_id, now, expiry_time, token))
    self.conn.commit()
    
    logger.info(f"Created lease for worker {owner_id} with token {token[:8]}...")
    return self.get_current_lease()  # Returns with token included
```

**Modify get_current_lease method** (lines 97-110, ENSURE token is returned):

```python
def get_current_lease(self):
    """Get current active lease with token"""
    now = time.time()
    query = """
        SELECT id, owner_id, created_at, expiry_time, token, status
        FROM leases
        WHERE status = 'ACTIVE' AND expiry_time > ?
        ORDER BY created_at DESC
        LIMIT 1
    """
    
    cursor = self.conn.execute(query, (now,))
    row = cursor.fetchone()
    
    if row:
        return {
            'lease_id': row[0],
            'owner_id': row[1],
            'created_at': row[2],
            'expiry_time': row[3],
            'token': row[4],  # INCLUDE TOKEN
            'status': row[5]
        }
    return None
```

**Add token validation method** (after get_current_lease):

```python
def validate_lease_token(self, worker_id, token):
    """Validate that worker has correct token for current lease"""
    current_lease = self.get_current_lease()
    
    if not current_lease:
        return False, "No active lease"
    
    if current_lease['owner_id'] != worker_id:
        return False, f"Lease held by worker {current_lease['owner_id']}, not {worker_id}"
    
    if current_lease['token'] != token:
        return False, "Invalid token for lease"
    
    return True, "Token valid"
```

### File: master.py

**Modify /lease endpoint** (lines 112-120):

```python
@app.route('/lease', methods=['GET'])
def get_lease():
    """Get current lease with token"""
    try:
        current_lease = db.get_current_lease()
        if current_lease:
            return jsonify({
                'lease_id': current_lease['lease_id'],
                'owner_id': current_lease['owner_id'],
                'token': current_lease['token'],  # Include token in response
                'expires_in': current_lease['expiry_time'] - time.time()
            }), 200
        else:
            return jsonify({'error': 'No active lease'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500
```

### File: worker.py

**Modify verify_lease_ownership method** (lines 280-310, ADD token validation):

```python
def verify_lease_ownership(self):
    """Verify with master that we still own the lease"""
    while True:
        try:
            if not self.worker_state.get('has_lease'):
                time.sleep(10)
                continue
            
            response = requests.get(
                self.master_url + '/lease',
                timeout=5
            )
            
            if response.status_code == 200:
                lease_info = response.json()
                
                # Verify both owner_id AND token match
                if (lease_info['owner_id'] == self.worker_id and
                    lease_info.get('token') == self.worker_state.get('lease_token')):
                    # Lease still valid
                    self.logger.debug(f"[worker{self.worker_id}] Lease ownership verified")
                else:
                    # Conflict detected!
                    self.logger.warning(f"[worker{self.worker_id}] LEASE CONFLICT DETECTED!")
                    self.logger.warning(f"Master says lease owner is worker {lease_info['owner_id']}")
                    
                    # Immediately stop execution
                    self.worker_state['has_lease'] = False
                    self.worker_state['execution_halted'] = True
                    
                    # Log the conflict
                    db.log_failure(
                        'LEASE_CONFLICT',
                        f"Token mismatch. Expected: {self.worker_state.get('lease_token')}, "
                        f"Got: {lease_info.get('token')}"
                    )
            else:
                self.logger.error(f"[worker{self.worker_id}] Failed to verify lease: {response.status_code}")
            
            time.sleep(10)
            
        except Exception as e:
            self.logger.error(f"[worker{self.worker_id}] Lease verification error: {e}")
            time.sleep(10)
```

**Modify execute_workload_loop** (ADD token check):

```python
def execute_workload_loop(self):
    """Execute workload while holding lease"""
    while True:
        try:
            if self.worker_state.get('has_lease') and not self.worker_state.get('execution_halted'):
                # Check token is still valid (double-check)
                current_lease = requests.get(
                    self.master_url + '/lease',
                    timeout=5
                ).json()
                
                if current_lease.get('token') == self.worker_state.get('lease_token'):
                    # Token still valid, execute workload
                    self.logger.info(f"[worker{self.worker_id}] Executing workload...")
                    self.worker_state['workload_count'] += 1
                    time.sleep(3)
                else:
                    # Token mismatch - stop execution
                    self.logger.warning(f"[worker{self.worker_id}] Token mismatch, stopping execution")
                    self.worker_state['has_lease'] = False
            else:
                time.sleep(3)
                
        except Exception as e:
            self.logger.error(f"[worker{self.worker_id}] Workload execution error: {e}")
            time.sleep(3)
```

**Severity of Fix**: HIGH  
**Risk**: MEDIUM (modifies critical security path)  
**Testing**: Run `/lease` endpoint and verify token is returned; Workers should use token in subsequent calls

---

## Issue 3: Database Active Lease Uniqueness Constraint

**Current State**: No database constraint for single active lease

**Fix**: Add unique index to database schema

**Changes Required**:

### File: database.py

**Modify init_database method** (lines 25-60, ADD index after table creation):

```python
# After CREATE TABLE leases statement, add:

# Ensure only one active lease at a time
cursor.execute("""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_active_lease 
    ON leases(owner_id) 
    WHERE status = 'ACTIVE' AND expiry_time > datetime('now')
""")

# Similarly for other lease constraints:
cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_lease_expiry 
    ON leases(expiry_time)
""")

cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_lease_status 
    ON leases(status)
""")
```

**Severity of Fix**: LOW  
**Risk**: LOW (database-level, non-breaking)  
**Testing**: Try to create two active leases in database; should fail with unique constraint error

---

## Issue 4: GET /state Endpoint on Workers

**Current State**: Workers don't have /state endpoint

**Fix**: Add endpoint to worker.py

**Changes Required**:

### File: worker.py

**Add new endpoint** (after other endpoints, around line 145):

```python
@app.route('/state', methods=['GET'])
def get_state():
    """Returns current worker state"""
    try:
        return jsonify({
            'worker_id': worker_instance.worker_id,
            'role': worker_instance.worker_state.get('role', 'STANDBY'),
            'has_lease': worker_instance.worker_state.get('has_lease', False),
            'lease_token': worker_instance.worker_state.get('lease_token', '')[:8] + '...',
            'workload_count': worker_instance.worker_state.get('workload_count', 0),
            'election_in_progress': worker_instance.worker_state.get('election_in_progress', False),
            'master_reachable': worker_instance.master_reachable,
            'master_consecutive_failures': worker_instance.master_consecutive_failures
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500
```

**Severity of Fix**: LOW  
**Risk**: LOW (new endpoint, non-breaking)  
**Testing**: Call `curl http://localhost:5002/state` and verify response

---

## Issue 5: Full Conflict Detection Protocol

**Current State**: Basic conflict detection, no formal protocol

**Fix**: Implement complete protocol in worker.py

**Changes Required**:

### File: worker.py

**Add conflict handler method** (after verify_lease_ownership):

```python
def handle_lease_conflict(self, master_owner, master_token):
    """Formally handle detected lease conflict"""
    self.logger.warning(f"[worker{self.worker_id}] HANDLING LEASE CONFLICT")
    self.logger.warning(f"[worker{self.worker_id}] Master says owner is worker {master_owner}")
    self.logger.warning(f"[worker{self.worker_id}] I claim owner is worker {self.worker_id}")
    
    # Step 1: Stop all execution immediately
    self.worker_state['execution_halted'] = True
    self.worker_state['has_lease'] = False
    self.logger.warning(f"[worker{self.worker_id}] STOPPED EXECUTION - accepting master authority")
    
    # Step 2: Clear invalid lease token
    self.worker_state['lease_token'] = None
    
    # Step 3: Log conflict for audit trail
    db.log_failure(
        'LEASE_CONFLICT',
        f"Worker {self.worker_id} had conflicting lease.\n"
        f"Master authority: Worker {master_owner}\n"
        f"Self-reported: Worker {self.worker_id}\n"
        f"Resolution: Halting execution and accepting master state"
    )
    
    # Step 4: Update metrics
    self.metrics.conflicts_detected += 1
    
    # Step 5: Wait for master to assign new state
    self.logger.info(f"[worker{self.worker_id}] Waiting for new lease assignment or sync from master...")
```

**Modify verify_lease_ownership to use conflict handler**:

```python
def verify_lease_ownership(self):
    """Verify with master that we still own the lease"""
    while True:
        try:
            if not self.worker_state.get('has_lease'):
                time.sleep(10)
                continue
            
            response = requests.get(self.master_url + '/lease', timeout=5)
            
            if response.status_code == 200:
                lease_info = response.json()
                master_owner = lease_info['owner_id']
                master_token = lease_info.get('token')
                my_token = self.worker_state.get('lease_token')
                
                # Check for conflicts
                if master_owner != self.worker_id:
                    # CONFLICT TYPE 1: Different owner
                    self.handle_lease_conflict(master_owner, master_token)
                    
                elif master_token != my_token:
                    # CONFLICT TYPE 2: Token mismatch
                    self.logger.error(f"[worker{self.worker_id}] TOKEN MISMATCH!")
                    self.logger.error(f"[worker{self.worker_id}] Expected: {my_token}")
                    self.logger.error(f"[worker{self.worker_id}] Got: {master_token}")
                    self.handle_lease_conflict(master_owner, master_token)
                    
                else:
                    # All checks pass
                    self.logger.debug(f"[worker{self.worker_id}] Lease ownership verified (token match)")
                    
            else:
                self.logger.error(f"[worker{self.worker_id}] Failed to verify lease: {response.status_code}")
            
            time.sleep(10)
            
        except Exception as e:
            self.logger.error(f"[worker{self.worker_id}] Lease verification error: {e}")
            time.sleep(10)
```

**Severity of Fix**: MEDIUM  
**Risk**: MEDIUM (modifies critical failure path)  
**Testing**: Simulate conflict scenario using manage.sh and verify graceful handling

---

## Summary of Fixes

| Issue | File | Lines | Complexity | Risk | Priority |
|-------|------|-------|------------|------|----------|
| Master→Worker Heartbeats | master.py | +30 | Low | Low | HIGH |
| Fencing Tokens | database.py, master.py, worker.py | +50 | Medium | Medium | HIGH |
| Active Lease Constraint | database.py | +10 | Low | Low | MEDIUM |
| GET /state Endpoint | worker.py | +15 | Low | Low | LOW |
| Conflict Detection Protocol | worker.py | +40 | Medium | Medium | MEDIUM |

**Total Changes**: ~145 lines of code  
**Estimated Implementation Time**: 2-3 hours  
**Estimated Testing Time**: 2-3 hours  

---

## Implementation Order (Recommended)

1. **First**: Master→Worker Heartbeats (enables proper detection)
2. **Second**: Database Active Lease Constraint (prevents bad states)
3. **Third**: Fencing Tokens (critical security feature)
4. **Fourth**: Conflict Detection Protocol (complete failure handling)
5. **Fifth**: GET /state Endpoint (for observability)

---

## Validation Checklist

After implementing each fix:

- [ ] Code compiles/runs without errors
- [ ] Unit tests pass (if applicable)
- [ ] Integration tests pass
- [ ] Docker containers start correctly
- [ ] Log messages show expected behavior
- [ ] Endpoints return correct responses
- [ ] Failure scenarios still work as designed
- [ ] No regressions in existing functionality

---

## Testing Each Fix

### Fix 1: Master→Worker Heartbeats
```bash
docker-compose up
# Watch master logs for "Sent heartbeat to worker" messages
docker-compose logs master | grep "Sent heartbeat"
```

### Fix 2: Fencing Tokens
```bash
curl http://localhost:5001/lease
# Should include 'token' field in JSON response
```

### Fix 3: Active Lease Constraint
```bash
sqlite3 master_data/cluster.db
SELECT COUNT(*) FROM leases WHERE status='ACTIVE' AND expiry_time > datetime('now');
# Should return 1 (enforced by database)
```

### Fix 4: GET /state Endpoint
```bash
curl http://localhost:5002/state
# Should return complete worker state as JSON
```

### Fix 5: Conflict Detection
```bash
./manage.sh scenario-split-brain
# Watch worker logs for conflict detection messages
./manage.sh logs worker1 | grep -i "conflict"
```
