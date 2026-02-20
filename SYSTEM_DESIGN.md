# System Design: Lease-Based High Availability Architecture

## 1. Detailed Architecture Explanation

### System Overview

The system implements a lightweight high availability framework using containerized nodes with explicit state management and deterministic coordination. The architecture consists of exactly three nodes: one master and two workers.

**Master Node Role**:
- Acts as the central coordinator for the cluster
- Maintains authoritative lease state in SQLite
- Monitors worker health via heartbeat signals
- Assigns active status and coordinates failover
- Responds to status queries and state synchronization requests

**Worker Nodes Role**:
- Execute application workload when holding active lease
- Send periodic heartbeat signals to master
- Maintain local replica of cluster state
- Participate in fallback leader election when master fails
- Verify lease ownership before executing critical operations

### Component Interactions

The three components interact through:
- **Heartbeat Channel**: Workers → Master (periodic signals every 5 seconds)
- **Lease Assignment**: Master → Workers (on startup and failover)
- **State Synchronization**: Master → Workers (every 10 seconds)
- **Election Coordination**: Worker → Worker (when master fails)
- **Status Queries**: Any node → Any node (diagnostic traffic)

### State Machine per Node

**Master States**:
- INITIALIZING: Starting up, loading cluster state
- ACTIVE: Monitoring workers, maintaining leases
- PASSIVE: Temporarily offline (transient state)

**Worker States**:
- JOINING: Connecting to master, requesting lease information
- STANDBY: Awaiting lease assignment
- ACTIVE: Executing workload under valid lease
- COORDINATOR: Temporary leader role during master failure
- FAILED: Unrecoverable failure state

### Initialization Sequence

1. Master starts and initializes SQLite database
2. Master loads persistent state from database
3. Master listens on `0.0.0.0:5001` for worker connections
4. Worker 1 connects and registers with master
5. Worker 2 connects and registers with master
6. Master assigns initial lease to Worker 1 (highest fallback priority)
7. Workers sync cluster state and begin heartbeat cycle
8. System enters steady-state operation

---

## 2. Network Design

### Topology

**Docker Bridge Network**: `ha-network` (172.20.0.0/16 subnet)

| Node | Hostname | Internal IP | Port | Service |
|------|----------|------------|------|---------|
| Master | `master` | 172.20.0.2 | 5001 | Coordination, Lease Assignment |
| Worker 1 | `worker1` | 172.20.0.3 | 5002 | Workload Execution |
| Worker 2 | `worker2` | 172.20.0.4 | 5003 | Workload Execution |

### Communication Endpoints

All communication uses HTTP REST on the bridge network.

**Master Endpoints**:
- `GET /status` - Returns current cluster state (lease owner, worker health, uptime)
- `POST /heartbeat` - Receive heartbeat from worker (body: `{worker_id: int, timestamp: float}`)
- `GET /lease` - Returns current active lease information
- `POST /sync_state` - Send state update to workers

**Worker Endpoints**:
- `GET /status` - Returns worker state (role, active lease, last master contact)
- `POST /master_heartbeat` - Receive heartbeat from master (indicates master alive)
- `GET /state` - Returns replicated cluster state
- `POST /lease_update` - Receive new lease assignment from master

### Communication Flow

**Heartbeat Flow (Periodic, every 5 seconds)**:
```
Worker1 → Master: POST /heartbeat {worker_id: 1, timestamp: <unix_time>}
Master  → Worker1: 200 OK {ack: true, lease_status: "active"}

Worker2 → Master: POST /heartbeat {worker_id: 2, timestamp: <unix_time>}
Master  → Worker2: 200 OK {ack: true, lease_status: "standby"}
```

**Master Heartbeat to Workers (Periodic, every 5 seconds)**:
```
Master  → Worker1: POST /master_heartbeat {timestamp: <unix_time>, lease_owner: 1}
Worker1 → Master: 200 OK {ack: true}

Master  → Worker2: POST /master_heartbeat {timestamp: <unix_time>, lease_owner: 1}
Worker2 → Master: 200 OK {ack: true}
```

**State Synchronization (Periodic, every 10 seconds)**:
```
Master  → Worker1: POST /sync_state {lease: {...}, workers: [...], epoch: N}
Worker1 → Master: 200 OK {state_applied: true}

Master  → Worker2: POST /sync_state {lease: {...}, workers: [...], epoch: N}
Worker2 → Master: 200 OK {state_applied: true}
```

**Lease Renewal (Triggered by Master every 10 seconds)**:
```
Master updates own database: UPDATE leases SET expiry = NOW() + 30 seconds WHERE owner_id = 1
Master → Worker1: POST /lease_update {owner: 1, start: <time>, expiry: <time>}
Worker1 → Master: 200 OK {lease_accepted: true}
```

### Network Reliability Assumptions

- All links are reliable (no message loss modeled)
- DNS resolution uses Docker's built-in network DNS
- TTL for HTTP connections: 30 seconds default
- Timeout for synchronous REST calls: 10 seconds
- Retry policy: No retries on 5xx errors (fail fast)

---

## 3. Lease Mechanism

### Lease Data Structure

Each lease record in SQLite contains:
```
{
  lease_id: int (primary key),
  owner_id: int (1=Worker1, 2=Worker2),
  start_time: float (Unix timestamp),
  expiry_time: float (Unix timestamp),
  duration_seconds: int (always 30),
  renewal_count: int (count of renewals),
  epoch: int (monotonic counter for lease changes)
}
```

### Lease Lifecycle

**Phase 1: Initial Assignment (on startup)**
- Master initializes database with lease record
- owner_id = 1 (Worker 1 gets priority)
- start_time = NOW()
- expiry_time = NOW() + 30 seconds
- epoch = 1

**Phase 2: Active Lease Period**
- Only Worker 1 can execute workload
- Worker 1 sends heartbeats to master
- Master tracks timestamp of last heartbeat

**Phase 3: Lease Renewal (every 10 seconds)**
- Master checks if expiry_time - NOW() < 20 seconds (renewal threshold)
- If renewal needed:
  - expiry_time = NOW() + 30 seconds
  - renewal_count += 1
  - epoch += 1
  - Write update to SQLite
- Master broadcasts renewal to current owner
- Current worker receives and acknowledges renewal

**Phase 4: Lease Revocation (on worker failure)**
- Master detects heartbeat timeout (15 seconds without signal)
- Master marks worker as FAILED in database
- Master revokes current lease:
  - SET expiry_time = NOW() (immediate expiration)
  - SET owner_id = NULL
  - epoch += 1
- Master assigns lease to next worker:
  - SET owner_id = 2
  - SET start_time = NOW()
  - SET expiry_time = NOW() + 30 seconds
  - epoch += 1
- Master notifies Worker 2 of new lease
- Old worker (Worker 1) transitions to STANDBY

**Phase 5: Lease Expiration (if never renewed)**
- If master crashes and doesn't renew for 30 seconds
- Lease becomes technically expired in SQLite
- Workers detect this during state sync
- Workers trigger fallback leader election

### Lease Verification Before Execution

Before executing critical workload, active worker:
1. Queries master for current lease: `GET /lease`
2. Receives: `{owner_id: 1, expiry_time: <future_time>}`
3. Verifies: owner_id == my_id AND expiry_time > NOW()
4. If valid: proceed with execution
5. If invalid: stop execution and transition to STANDBY
6. If no response: assume master failed, initiate fallback election

### Lease Conflict Resolution

If worker detects it holds lease but master says otherwise:
1. Worker sends conflict notification to master
2. Master investigates:
   - Checks authoritative database
   - Verifies requesting worker's claim
3. Master responds with authoritative lease state
4. Conflicting worker accepts master's decision
5. If master unresponsive for 15 seconds: worker invokes fallback election

---

## 4. Heartbeat Mechanism

### Heartbeat Signals

**Worker-to-Master Heartbeat** (every 5 seconds):
- HTTP POST to `http://master:5001/heartbeat`
- Payload: `{worker_id: <int>, timestamp: <unix_epoch_float>}`
- Expected response: 200 OK with `{ack: true, lease_status: "active"|"standby"}`
- Timeout: 10 seconds
- On timeout: Mark connection failed but continue operation

**Master-to-Worker Heartbeat** (every 5 seconds):
- HTTP POST to `http://worker{1|2}:500{2|3}/master_heartbeat`
- Payload: `{timestamp: <unix_epoch_float>, lease_owner: <int>}`
- Expected response: 200 OK with `{ack: true}`
- Timeout: 10 seconds
- On timeout: Increment failure counter for that worker

### Heartbeat Processing

**On Master Side**:
```
When heartbeat received from worker_id:
  1. Extract timestamp from payload
  2. Calculate latency = NOW() - timestamp
  3. Record in database:
     UPDATE worker_health SET 
       last_heartbeat = NOW(),
       last_heartbeat_latency = latency,
       consecutive_failures = 0,
       last_status = "HEALTHY"
  4. Send response with current lease info
```

**On Worker Side**:
```
When heartbeat sent to master:
  1. Record send time and payload
  2. Wait for response (timeout: 10 seconds)
  3. If response received:
     - Check lease status in response
     - If status == "active": allow workload execution
     - If status == "standby": pause workload execution
     - Update master_last_contact = NOW()
     - Set master_reachable = true
  4. If timeout or connection error:
     - Increment master_heartbeat_failed counter
     - Set master_reachable = false
     - If consecutive failures >= 3 (15 seconds): assume master dead
```

### Heartbeat Timeout Detection

**Failed Worker Detection**:
- Master waits 15 seconds (3 heartbeat intervals) without signal
- After 15 seconds: mark worker as FAILED
- Action: Revoke lease, assign to standby worker

**Failed Master Detection**:
- Worker waits 15 seconds without master heartbeat response
- After 15 seconds: mark master as FAILED
- Action: Initiate fallback leader election

### Heartbeat Payload Format

```json
{
  "worker_id": 1,
  "timestamp": 1707829845.1234,
  "local_time": "2026-02-13T10:30:45.123Z",
  "state_version": 42
}
```

Response (from master):
```json
{
  "ack": true,
  "timestamp": 1707829845.5678,
  "lease_status": "active|standby",
  "lease_owner": 1,
  "master_epoch": 42
}
```

---

## 5. Failure Detection Logic

### Detection Mechanisms

**Type 1: Worker Failure Detection (by Master)**

Trigger:
- Worker heartbeat not received for 15 seconds (3 intervals of 5 seconds each)

Detection Algorithm:
```
Every 5 seconds on master:
  FOR each worker in workers:
    time_since_heartbeat = NOW() - worker.last_heartbeat_time
    IF time_since_heartbeat > 15 seconds:
      IF worker.status != FAILED:
        Mark worker as FAILED
        Log "Worker {id} failed - no heartbeat for 15 seconds"
        Trigger failover: revoke_lease_and_reassign()
      ENDIF
    ELSE IF time_since_heartbeat > 5 seconds:
      Increment consecutive_timeouts
      IF consecutive_timeouts >= 2:
        Log warning "Worker {id} may be unhealthy"
    ENDIF
  ENDFOR
```

**Type 2: Master Failure Detection (by Workers)**

Trigger:
- Master heartbeat/response not received for 15 seconds
- Multiple worker-to-master POST requests timeout

Detection Algorithm (on each worker):
```
Every 5 seconds on worker:
  
  // Check master heartbeat
  IF master_last_heartbeat_response_time exists:
    time_since_contact = NOW() - master_last_heartbeat_response_time
  ELSE:
    time_since_contact = NOW() - process_start_time
  ENDIF
  
  IF time_since_contact > 15 seconds:
    IF master_failure_detected == false:
      master_failure_detected = true
      Log "Master failure detected - starting fallback election"
      Initiate_fallback_leader_election()
    ENDIF
  ELSE IF time_since_contact > 5 seconds:
    Increment master_heartbeat_failures
  ENDIF
```

**Type 3: Network Partition Detection**

Trigger:
- Master cannot reach any worker for 15 seconds
- Worker cannot reach master for 15 seconds

Detection (on master):
```
IF all workers marked FAILED:
  IF no worker was FAILED before:
    Log "Possible network partition - all workers unreachable"
    Action: Continue monitoring, don't reassign

IF master realizes isolated:
  Increment isolation_counter
  IF isolation_counter > 30 seconds:
    Assume master is partitioned from cluster
    Suspend state changes
```

Detection (on worker):
```
IF master_reachable = false AND master_last_contact > 15 seconds:
  Check if other workers reachable:
    If yes: master is failed, trigger election
    If no: possible network partition, stop execution, wait
```

### State Transitions on Failure

**Master → Worker Failure**:
```
WORKER_HEALTHY 
  ↓ (no heartbeat for 15s)
WORKER_FAILED 
  ↓ (master action)
LEASE_REVOKED
  ↓ (if other worker available)
NEW_WORKER_ASSIGNED_LEASE
```

**Master → Standby Worker**:
```
STANDBY_HEALTHY
  ↓ (master failure detected)
STANDBY_DETECTING_MASTER_FAILURE
  ↓ (no master contact for 15s)
STANDBY_INITIATING_ELECTION
```

### Failure Logging

Each failure detection triggers:
1. Timestamp recording in SQLite `failure_log` table
2. Reason code for failure type
3. State snapshot at time of failure
4. Remedial action taken (if any)

---

## 6. Leader Election Logic

### Fallback Leader Election Algorithm

**Trigger**: Master failure detected by workers (no heartbeat for 15 seconds)

**Algorithm**: Deterministic Priority-Based Selection

```
On each worker when master failure detected:

1. Query own priority_id from config:
   Worker1: priority_id = 100
   Worker2: priority_id = 50

2. Increment election_epoch
   
3. Create election state:
   {
     election_id: <random_uuid>,
     epoch: election_epoch,
     initiator_id: my_worker_id,
     candidates: [
       {id: 1, priority: 100},
       {id: 2, priority: 50}
     ]
   }

4. Select coordinator deterministically:
   selected_coordinator = candidates.max_by(priority)
   // Result: Worker 1 (priority 100) wins

5. IF I am selected coordinator:
     Transition to COORDINATOR state
     Begin temporary coordination duties
   ELSE:
     Transition to WAITING_FOR_COORDINATOR state
     Send acknowledgment to coordinator
   ENDIF

6. If I am coordinator, my duties:
   - Accept worker heartbeats
   - Maintain temporary lease state
   - Do NOT modify authoritative lease (stored only on master)
   - Verify split-brain: ensure master truly dead
   - If master recovers: revert to STANDBY, re-sync with master
```

### No Voting, No Consensus

Key differences from Raft/Paxos:
- **No voting phase**: Selection is predetermined by priority
- **No proposal/acceptance**: Priority is fixed at deployment
- **No network quorum**: Works with 2 nodes (system survives any single node failure)
- **Timeout-driven**: Election triggered by elapsed time, not by majority votes

### Deterministic Behavior

**Elected Coordinator**:
- Worker 1 ALWAYS elected during master failure (priority 100 > 50)
- Election result is identical across all nodes
- No divergence possible

**Temporary Coordination Duties**:
- Worker 1 acts as temporary master
- Accepts heartbeats from Worker 2
- Does NOT modify persistent SQLite state on master
- Maintains only in-memory coordination state

### Master Recovery

When master restarts:
1. Master becomes reachable again
2. Workers receive master heartbeat
3. Worker 1 detects true master is alive
4. Worker 1 transitions from COORDINATOR → STANDBY
5. Workers re-sync with master to get authoritative state
6. Master reclaims full coordination role

### Election State Persistence

Temporary election state stored locally but NOT persisted:
- Worker 1 elected_coordinator flag (in-memory only)
- Coordination state version (in-memory only)
- Once master restarts, all temporary state discarded

---

## 7. Split-Brain Prevention Strategy

### Split-Brain Scenario Definition

Split-brain occurs when:
- Master and worker(s) both claim to be active leaders
- Two workers independently execute workload
- Conflicting state mutations occur
- Data consistency violated

### Prevention Mechanism 1: Single Active Lease

**Fundamental Rule**: Only ONE worker can hold active lease at any moment

Implementation:
```
Before executing workload, active worker MUST:
  1. Query master for current lease: GET http://master:5001/lease
  2. Parse response: {owner_id: X, expiry_time: T}
  3. Verify: owner_id == my_id
  4. Verify: expiry_time > NOW()
  5. If both true: proceed with execution
  6. If false: STOP execution, transition to STANDBY
```

Database constraint:
```sql
CREATE UNIQUE INDEX idx_active_lease ON leases(owner_id) 
WHERE expiry_time > strftime('%s', 'now');
```

Only one row can satisfy active lease condition at any time.

### Prevention Mechanism 2: Epoch-Based Verification

**Epoch**: Monotonically increasing counter for lease authority

Each lease change increments epoch:
```
Initial: epoch = 1
After first renewal: epoch = 2
After revocation: epoch = 3
After reassignment: epoch = 4
```

Worker execution verification:
```
Before executing:
  1. Get master's current epoch: {epoch: E, owner_id: O}
  2. Compare with local epoch
  3. If local_epoch < master_epoch: state is stale, stop execution
  4. If local_epoch == master_epoch: state consistent, proceed
  5. If local_epoch > master_epoch: impossible, error state / stop
```

### Prevention Mechanism 3: Fencing Token

Each lease assignment includes unforgeable token:
```
{
  lease_id: UUID,
  owner_id: 1,
  token: <random_128bit_hex>,
  expiry_time: T
}
```

Worker must present token in API requests:
```
POST /execute_task HTTP/1.1
Authorization: Bearer <lease_token>
```

Master validates token:
```
IF token != current_lease.token:
  Return 403 Forbidden
  Log token mismatch
```

Old tokens from revoked leases become invalid.

### Prevention Mechanism 4: Master Authoritative State

Workers maintain **replica** only:
- Workers sync state FROM master every 10 seconds
- Workers CANNOT modify master's SQLite independently
- Only master updates persistent lease table
- Workers cannot write to master's database

During temporary coordination (master failure):
- Worker 1 maintains only in-memory state
- Does NOT write to SQLite on any node
- Once master recovers: all temporary state discarded

### Prevention Mechanism 5: Conflict Detection and Halt

Conflict detection algorithm:
```
On worker, every 10 seconds:
  
  1. Query master for current lease
  2. Parse: {owner_id: O, token: T, epoch: E}
  3. Check local state: {owner_id: MY_ID, token: LOCAL_T, epoch: LOCAL_E}
  
  IF O != MY_ID:
    # Master says I don't own lease but I'm executing
    Log "CONFLICT: Master revoked lease, halting execution"
    Stop all workload execution
    Transition to STANDBY
    Stop querying master (wait for manual intervention or restart)
    
  IF T != LOCAL_T:
    # Token mismatch - my lease was revoked and reassigned
    Log "CONFLICT: Lease token changed, my lease revoked"
    Stop execution immediately
    Clear cached lease state
    
  IF E < LOCAL_E:
    # Master epoch older than mine (shouldn't happen)
    Log "ERROR: Master epoch < local epoch"
    Stop execution (assume corruption)
    Transition to FAILED state
```

### Prevention Mechanism 6: Network Partition Handling

If network partition occurs:
```
Scenario: Master partitioned from both workers

Master side:
  - Cannot reach any worker
  - Logs "All workers unreachable"
  - Does NOT change lease (no new assignments)
  - Maintains existing lease until expiration
  - If isolation > 30s: warns "possible partition"

Worker side:
  - Cannot reach master
  - Initiates fallback leader election
  - Worker 1 becomes temporary coordinator
  - Worker 1 continues accepting heartbeats from Worker 2
  - CRITICAL: Worker 1 does NOT modify SQLite on any node
  - Only sends intra-worker coordination messages

When partition heals:
  - Master sees workers reappear
  - Workers see master reappear
  - Master wins authoritative state (master's SQLite is authoritative)
  - Workers re-sync and discard temporary election state
```

### Why Split-Brain Cannot Occur

**Proof by exhaustion**:

Case 1: Master alive, both workers try to be active
- Both query master before executing
- Master responds with single lease owner
- Only one gets affirmative response
- Other halts execution ✓

Case 2: Master dead, temporary coordinator elected
- Worker 1 elected via deterministic priority
- Worker 1 maintains in-memory state only
- Worker 1 does NOT write to SQLite
- When master recovers: Worker 1 recognizes true master and submits to it
- Split-brain prevented ✓

Case 3: Network partition (master isolated from workers)
- Master cannot assign new leases (no worker contact)
- Workers maintain temporary coordination without modifying persistent state
- When partition heals: master's SQLite is source of truth
- Workers accept master's version ✓

Case 4: Cascading worker failures
- Master detects failure via heartbeat timeout
- Master revokes lease from failed worker
- Master assigns to standby worker
- Only one active at a time ✓

---

## 8. Data Consistency Approach

### Consistency Model: Eventual Consistency with Strong Lease Guarantees

**Strong Guarantees** (ACID-like):
- Lease ownership: ALWAYS atomic and exclusive
- Single active: ALWAYS one worker holds lease
- Authority: Master's SQLite is ALWAYS authoritative

**Weak Consistency** (Best-effort):
- Worker state replica: Eventually consistent
- Health status: Eventually consistent (heartbeat-based)
- Metrics: Eventually consistent

### State Entities and Consistency Levels

**Entity 1: Active Lease** (STRONG CONSISTENCY - Atomic)

Definition: Single row in `leases` table with `owner_id` set and `expiry_time > NOW()`

Master behavior:
```
When assigning lease:
  BEGIN TRANSACTION
    UPDATE leases SET owner_id = NULL WHERE expiry_time > NOW()  -- revoke current
    INSERT INTO leases VALUES (...)  -- create new lease
    SET epoch += 1
  COMMIT
  
Atomicity: All-or-nothing, enforced by SQLite
Durability: Written to disk, survives master crash
Visibility: Next heartbeat, workers learn new lease
```

Worker behavior:
```
Before executing:
  GET /lease from master
  Verify in-memory: lease owner == me AND not expired
  Execute only if verified
```

**Entity 2: Worker Health Status** (EVENTUAL CONSISTENCY)

Definition: `worker_health` table with `last_heartbeat`, `status`, `consecutive_failures`

Master behavior:
```
On heartbeat received:
  UPDATE worker_health SET 
    last_heartbeat = NOW(),
    status = 'HEALTHY'
  
On heartbeat timeout (15s):
  UPDATE worker_health SET
    status = 'FAILED'
```

Replication to workers:
```
Master → Workers via POST /sync_state every 10 seconds:
  Send entire worker_health table
  Workers merge into local replica
  
Workers update local copy:
  health_local = health_from_master
  But do NOT write to master database
```

Consistency: Eventually consistent after 10-15 seconds

**Entity 3: State Synchronization** (EVENTUAL CONSISTENCY)

Master synchronization broadcast (every 10 seconds):
```
POST /sync_state to all workers:
{
  "timestamp": 1707829845.1234,
  "state_version": 42,
  "epoch": 100,
  "active_lease": {
    "owner_id": 1,
    "expiry_time": 1707829900.0000,
    "token": "abc...def"
  },
  "worker_health": [
    {id: 1, status: "HEALTHY", last_heartbeat: T1},
    {id: 2, status: "HEALTHY", last_heartbeat: T2}
  ],
  "cluster_state": "NORMAL"
}
```

Worker local state update:
```
When receiving /sync_state update:
  1. Extract epoch from payload
  2. IF epoch < local_epoch: discard (stale)
  3. IF epoch == local_epoch: merge non-conflicting fields
  4. IF epoch > local_epoch: apply all updates
  
Local epoch semantics:
  - Tracks number of state changes seen
  - Used to detect and discard stale updates
  - Monotonically increases
```

**Entity 4: Metrics and Logs** (WEAK, FOR OBSERVABILITY ONLY)

- No consistency guarantees
- Each node logs independently
- Used for debugging and monitoring, not for correctness
- Eventual consistency acceptable

### Read/Write Model

**Master (Authoritative)**:
- Reads: SQLite queries (strong consistency within single node)
- Writes: All lease changes written to SQLite (durable)

**Workers (Replicas)**:
- Reads: In-memory state (fast, potentially stale)
- Writes: NO writes to persistent state during active operation
- Special case: Temporary coordination only in-memory, no persistence

### Convergence Guarantee

**Theorem**: System converges to single source of truth after master recovery.

Proof:
```
When master recovers after being offline:
  1. Master queries its SQLite: reads authoritative lease state
  2. Master broadcasts state to all workers
  3. Workers receive state_version E from master
  4. Workers update local_epoch = E
  5. All nodes now share identical state view
  
Time to convergence: One sync cycle (10 seconds)
```

### Consistency During Master Failure

During master temporary unavailability (< 30 seconds):
- Workers maintain in-memory replica without modification
- Temporary coordinator maintains consistency without modifying SQLite
- No new canonical state created
- When master recovers: temporary state discarded, true state restored

During master permanent loss (replaced by failover):
- New master instance starts with same SQLite (replicated)
- OR new master starts empty, workers help rebuild state
- Workers re-sync with new master
- Consistency re-established within one sync cycle

### Write Ordering and Causality

All state changes ordered by:
1. Master timestamp (global order)
2. Epoch counter (causal order)
3. SQLite transaction ID (local order on master)

Causality preserved:
```
Lease change A at epoch E1
Lease renewal B at epoch E2 (E2 > E1)

Any worker seeing B has also seen A (causal consistency)

If worker sees E2:
  - Must have seen E1 (total order)
  - State of A applied before B
```

---

## 9. Failure Scenarios and System Behavior

### Scenario 1: Worker 1 Fails (Active Worker)

**Initial state**:
- Worker 1: ACTIVE, holds lease
- Worker 2: STANDBY
- Master: ACTIVE

**Sequence of events**:

T=0s: Worker 1 crashes
- Worker 1 stops sending heartbeats to master
- Worker 1 stops responding to master heartbeats

T=5s: Master detects no heartbeat from W1
- Master queries database: last_heartbeat(W1) = T-5s
- Time since heartbeat = 5 seconds (below threshold)
- No action yet

T=10s: No heartbeat again
- Master: last_heartbeat(W1) = T-10s
- consecutive_failures(W1) = 2
- Warning logged but threshold not reached

T=15s: Third missed heartbeat
- Master: last_heartbeat(W1) = T-15s
- consecutive_failures(W1) = 3
- **THRESHOLD REACHED**: Declare W1 FAILED

Master failover action:
```
1. Revoke lease from W1:
   UPDATE leases SET expiry_time = NOW() WHERE owner_id = 1
   
2. Create new lease for W2:
   INSERT INTO leases (owner_id, start_time, expiry_time, epoch)
   VALUES (2, NOW(), NOW() + 30s, epoch+1)
   
3. Notify W2 of new lease:
   POST http://worker2:5003/lease_update
   Payload: {owner_id: 2, start_time: T, expiry_time: T+30, epoch: N}
   
4. Update master state:
   UPDATE worker_health SET status = 'FAILED' WHERE id = 1
   SET cluster_state = 'DEGRADED'
   SET last_failover_time = NOW()
```

T=15-20s: Worker 2 transitions
- W2 receives lease_update from master
- W2 verifies: new lease_owner == 2 ✓
- W2 transitions: STANDBY → ACTIVE
- W2 begins executing workload
- W2 sends heartbeats to master

**System behavior**:
- Downtime: 15 seconds (detection + transition time)
- Data loss: None (transaction in-flight may be lost)
- Recovery: Complete, system fully operational
- Worker 1 status: FAILED, isolated

**Recovery** (if Worker 1 restarts):
- W1 comes back online
- W1 connects to master: requests state
- Master responds: lease_owner = 2, state_version = N
- W1 recognizes it doesn't own lease
- W1 transitions: FAILED → JOINING → STANDBY
- System returns to healthy state

### Scenario 2: Worker 2 Fails (Standby Worker)

**Initial state**:
- Worker 1: ACTIVE, holds lease
- Worker 2: STANDBY
- Master: ACTIVE

**Sequence of events**:

T=0s: Worker 2 crashes
- No impact on active workload (W2 is standby anyway)
- W2 stops heartbeating

T=15s: Master detects W2 failure
- Master marks W2 as FAILED
- No failover unnecessary (W1 already active)
- Log entry: "Worker 2 failed, but system continues (standby failure)"

**System behavior**:
- Downtime: None (system continues)
- Degradation: System now has no redundancy
- Critical state: If W1 fails now, complete loss

**Recovery** (if Worker 2 restarts):
- W2 joins cluster as STANDBY again
- System returns to redundant state

### Scenario 3: Master Fails

**Initial state**:
- Master: ACTIVE
- Worker 1: ACTIVE, holds lease
- Worker 2: STANDBY

**Sequence of events**:

T=0s: Master crashes (e.g., docker stop master)
- Master stops sending heartbeats to workers
- Master stops responding to worker heartbeats

T=5s: Workers send heartbeats to master
- No response (timeout after 10s)
- Workers log: "Master heartbeat failed"

T=10-15s: Multiple heartbeat failures accumulate
- W1: master_consecutive_failures = 2-3
- W2: master_consecutive_failures = 2-3

T=15s: Workers declare master DEAD
- W1 executes:
  ```
  IF master_consecutive_failures >= 3:
    master_dead = true
    election_epoch += 1
    Initiate_fallback_leader_election()
  ```

Fallback leader election:
```
W1: priority_id = 100 (highest)
W2: priority_id = 50

Selected: W1 (100 > 50) [Deterministic, no voting]

W1 transitions: ACTIVE (with lease) → COORDINATOR
W2 transitions: STANDBY → WAITING_FOR_COORDINATOR

W1 temporary duties:
  - Accept heartbeats from W2
  - Maintain in-memory lease state
  - Do NOT modify any SQLite database
  - Continue executing workload
  
W2 acknowledgment:
  - Recognize W1 as temporary coordinator
  - Send heartbeats to W1 instead of master
  - Do NOT execute workload (only one active allowed)
```

**System behavior during master failure**:
- T=0-15s: Detection phase, no action, normal operation
- T=15s: Failover triggered
- T=15-20s: Election and role transition
- T=20s onwards: System continues with temporary coordinator
- Downtime: ~5 seconds (detection delay + transition)
- Data loss: None (workers maintain state in memory)
- Critical data: Not safe to modify until master returns

**Master Recovery** (e.g., docker start master):

T=N: Master restarts
- Master loads SQLite from disk (persistent state)
- Master listens on port 5001 again
- Master sends heartbeats to workers

T=N+5: Workers receive authentic master heartbeat
- W1: detects true master is alive
- W1: timestamp from master is newer than own election time
- W1 verifies: master_timestamp > election_initiation_time
- W1 recognizes: true master has recovered
- W1 transitions: COORDINATOR → STANDBY (releases temporary role)
- W2 remains STANDBY

T=N+10: Full synchronization
```
Master → all workers: POST /sync_state
  Send authoritative state from SQLite
  
Workers receive state:
  - Lease: owner_id = 1 (W1 still owner from before master failure)
  - Epoch: same as before
  
Workers sync: Reset local_epoch = master_epoch
Workers return to normal replication mode
```

**Post-recovery system state**:
- W1: ACTIVE (retains lease, continues workload)
- W2: STANDBY
- Master: ACTIVE (authoritative again)
- Temporary election state: Discarded entirely
- SQLite on master: Unchanged (master has persistent state)

### Scenario 4: Network Partition

**Initial state**:
- Master: ACTIVE
- Worker 1: ACTIVE, holds lease
- Worker 2: STANDBY
- Network: Normal connectivity

**Network partition created** (e.g., docker network disconnect ha-network worker1):

Partition topology:
```
PARTITION A:          PARTITION B:
  Master                Worker1
  Worker2
```

**Timeline in Partition A (Master + W2)**:

T=0s: Partition occurs
- Master can reach Worker 2
- Master cannot reach Worker 1

T=5-10s: Master continues heartbeating W2
- W2 responds normally
- W1: No heartbeats from master (network disconnected)
- Master still sees W1 as active lease holder

T=15s: Master detects W1 failure
- Master: last_heartbeat(W1) = T-15s
- Master: Mark W1 as FAILED
- Master action: Revoke W1 lease, assign to W2
- Master thinks: "W1 crashed, reassigning to W2"

**Timeline in Partition B (Worker1 alone)**:

T=5-15s: W1 cannot reach master
- W1 tries POST /heartbeat to master
- Network timeout (no routing)
- W1: master_consecutive_failures accumulates

T=15s: W1 declares master dead
- W1: Initiate fallback election
- W1 wins election (priority 100)
- W1 transitions: ACTIVE (with old lease) → COORDINATOR (temporary)
- W1 assumes: "Master failed, I'm now coordinator"
- W1 continues executing workload (has valid cached lease)

**Result: SPLIT-BRAIN SITUATION**

State divergence:
```
Partition A (Master + W2):
  - Master database: W2 has lease
  - W2 executing workload
  
Partition B (W1 alone):
  - W1 has cached lease (old, not revoked)
  - W1 executing workload as coordinator
  
TWO NODES EXECUTING = SPLIT-BRAIN
```

**Why split-brain prevention fails during partition**:

The split-brain prevention mechanisms assume some level of connectivity:
- Lease token mechanism: Works IF worker can query master before executing
- Conflict detection: Works IF worker can query master every 10 seconds
- During partition: W1 isolated, cannot query master

**Mitigation during partition**:

Split-brain prevention Mechanism 6 (Network Partition Handling) applies:

```
W1 (isolated, elected coordinator):
  - After 10 seconds: realizes it cannot contact W2
  - Initiates health check of cluster:
    - Can reach Worker 2? No
    - Can reach Master? No
  - Determination: Complete partition, I'm totally isolated
  -Decision: Execute work with **extreme caution**
  
In practice:
  - If mission-critical: HALT all workload (safe choice)
  - If best-effort: Continue with local-only operations
  - Assumption: No external clients can reach W1 in partition
```

**Post-partition recovery** (network heals):

T=K: Partition heals
- Network connectivity restored between Partition A and B

Master + W2 + W1 all reconnect:

```
Master perspective:
  - Sees W1 reappearing
  - Database says: W2 has current lease
  - Message to W1: "You don't own lease, sync with cluster"
  
W1 perspective:
  - Sees master reappearing
  - Master responds: "W2 is current lease owner"
  - W1: "I was wrong, I'm not coordinator"
  - W1 reverts: COORDINATOR → STANDBY
  - W1 stops executing
  
W2 perspective:
  - Confirms: Yes, I own lease per master
  - Continues executing
```

**Post-recovery**: Master's authoritative state wins, W1 stops execution.

**Data consistency post-partition**:
- Any writes by W1 during partition: **LOST** (not replicated to master)
- Any writes by W2 during partition: **KEPT** (replicated to master)
- Inconsistency present: W1 has local state that conflicts with W2's writes
- Application must handle: Last-write-wins OR manual reconciliation

### Scenario 5: Cascading Failures (W1 fails, then W2 fails)

**Sequence**:

T=0s: W1 crashes
- Master detects failure at T=15s
- Master assigns lease to W2

T=10s: W2 crashes (while W1 still down)

T=15s: Master detects W2 failure
- Master: Both workers now FAILED
- Lease: No active owner available
- Status: CRITICAL - no standby worker

Master behavior:
```
UPDATE leases SET owner_id = NULL WHERE id = current_lease_id
cluster_state = 'NO_SERVICE'
Log: "All workers failed - cluster degraded"

Master continues:
  - Monitoring for worker recovery
  - If any worker restarts: restart assignment
```

System behavior:
- No active worker available
- Service completely unavailable
- Loss of redundancy

Recovery: Either worker must restart
```
If W2 restarts first:
  Master detects: W2 healthy again
  Master assigns lease to W2
  System partially recovered (no redundancy)

If W1 restarts:
  W1 requests state from master
  Master: "W2 owns lease"
  W1 accepts STANDBY role
  If W2 still down: W1 becomes active
```

---

## 10. Testing Methodology

### Unit-Level Testing

**Test 1: Lease Data Structure Validation**
- Verify lease record constraints (owner_id, expiry_time)
- Test epoch increment logic
- Validate: only one owner per lease

**Test 2: Heartbeat Interval Calculation**
- Verify: heartbeat sent every 5 seconds ± 100ms
- Verify: timeout triggers at 15 seconds exactly
- Validate: missed count accumulation

**Test 3: Epoch Ordering**
- Verify: epoch always monotonically increases
- Test: epoch comparison for state freshness
- Validate: epoch never decreases

**Test 4: Priority-Based Election**
- Test election with W1 (priority 100), W2 (priority 50)
- Verify: W1 always selected (deterministic)
- Validate: repeatable across multiple runs

### Integration Testing

**Test 5: Normal Operation Lifecycle (No Failures)**

Setup:
- Start Master, Worker1, Worker2 on Docker network
- Allow system 30 seconds to stabilize

Execution:
- Verify heartbeats exchanged every 5 seconds (from logs)
- Verify master's database shows:
  - Active lease owner: Worker 1
  - Worker 1 status: HEALTHY
  - Worker 2 status: HEALTHY
- Verify Worker 1 executes dummy workload continuously
- Verify state synchronization messages every 10 seconds

Expected result: System runs 60 seconds with zero events, stable state

**Test 6: Worker 1 Failure and Failover**

Setup:
- Start system normally (60 seconds of stable operation)
- Verify W1 owns lease and is executing

Execution:
- T=0: Execute `docker stop worker1`
- T=5-10: Observe master logs show "heartbeat timeout from worker1"
- T=15: Observe master assigns lease to Worker 2
- T=15-20: Observe Worker 2 begins executing workload
- Verify state changes recorded in master's SQLite:
  - worker_health(1) = FAILED
  - leases.owner_id = 2
  - leases.epoch incremented

Expected result: Failover occurs within 20 seconds, W2 becomes active

**Test 7: Worker 2 Failure (Standby Failure)**

Setup: System running normally

Execution:
- T=0: Execute `docker stop worker2`
- No interruption to workload (W2 was standby)
- T=15: Observe master marks W2 as FAILED
- W1 continues executing without pause

Expected result: Zero downtime, workload continuous

**Test 8: Master Failure and Fallback Election**

Setup: System running normally with W1 executing

Execution:
- T=0: Execute `docker stop master`
- T=5-10: Observe workers' logs: "master heartbeat failed"
- T=15: Observe logs show:
  - W1: "Declaring master dead"
  - W1: "Initiating fallback election"
  - W1: "Elected as temporary coordinator (priority: 100)"
  - W2: "Acknowledging W1 as coordinator"
- W1 continues executing workload
- W2 transitions to WAITING_FOR_COORDINATOR

Expected result: Failover within 20 seconds, no data loss, system continues

**Test 9: Master Recovery**

Setup: Continuation of Test 8 (master stopped)

Execution:
- T=0: Execute `docker start master`
- T=5-10: Observe master re-establishes heartbeat
- Observe workers' logs:
  - W1: "Master recovered, relinquishing coordination role"
  - W1: "Transitioning from COORDINATOR to STANDBY"
  - Master: "Resynchronizing cluster state"
  - W1: "Accepting state from authoritative master"
- W1 remains active (still has lease from before)
- W2 remains standby

Expected result: Master reintegrates without split-brain, system returns to pre-failure state

**Test 10: Network Partition - Worker Isolated**

Setup: System running normally

Execution:
- T=0: Execute `docker network disconnect ha-network worker1`
- W1 is isolated, can only reach itself
- T=5-10: Logs show:
  - W1: "Cannot reach master"
  - Master: "Worker1 unreachable"
  - W2: Normal operation continues
- T=15: Master marks W1 as FAILED, reassigns lease to W2
- T=15: W1 initiates fallback election, selects itself as coordinator
- **RESULT**: W1 executing (in partition), W2 executing (in partition), split-brain

Expected result: Partition correctly triggers failover in partition A, temporary split-brain during partition (by design), recovery when partition heals

**Test 11: Network Partition - Restore**

Setup: Continuation of Test 10 (partition active)

Execution:
- T=0: Execute `docker network connect ha-network worker1`
- Network healed, full connectivity restored
- Observe logs:
  - W1: "Master reappeared"
  - Master: "Worker1 reappeared"
  - W1: "Authoritative status from master: W2 owns lease"
  - W1: "Stopping execution, transitioning to STANDBY"
  - W2: "Continuing as active"
- Verify master's state wins over W1's temporary state

Expected result: Recovery successful, no permanent split-brain, consistency restored

### Observability during Tests

**Log messages to monitor**:
- Master: "Worker {id} failed - no heartbeat for 15 seconds"
- Master: "Assigning lease to worker {id}"
- Worker: "Received lease assignment"
- Worker: "Sending heartbeat to master"
- Worker: "Master heartbeat timeout"
- Worker: "Electing temporary coordinator"
- Worker: "Elected as coordinator"

**Database queries to run**:
```sql
SELECT * FROM leases ORDER BY updated_at DESC LIMIT 1;
SELECT * FROM worker_health;
SELECT COUNT(*) FROM failure_log;
SELECT * FROM failure_log ORDER BY timestamp DESC LIMIT 5;
```

**Timeline recording**:
- T1 = failure injection time
- T2 = failure detection time
- T3 = failover complete time
- Metrics: Detection time = T2 - T1, Failover time = T3 - T2, Total = T3 - T1

### Failure Injection Library

Standardized ways to inject failures:

```bash
# Worker failure
docker stop worker1

# Master failure
docker stop master

# Network partition
docker network disconnect ha-network worker1

# Network restore
docker network connect ha-network worker1

# Cascading failures
docker stop worker1
sleep 10
docker stop worker2

# Recovery (any node)
docker start <container_name>
```

---

## 11. Observability and Metrics

### Metrics Collection Points

**Master-Side Metrics**:

1. **Lease Metrics**:
   - `lease.owner_id`: Current lease owner (gauge)
   - `lease.epoch`: Current lease epoch (counter)
   - `lease.renewals_total`: Total renewals since startup (counter)
   - `lease.assignment_total`: Total lease assignments (counter)
   - `lease.revocation_total`: Total lease revocations (counter)

2. **Worker Health Metrics**:
   - `worker.heartbeat_received_total`: Total heartbeats received per worker (counter)
   - `worker.heartbeat_timeout_total`: Total timeouts per worker (counter)
   - `worker.status`: Current status per worker (gauge, integer: 0=HEALTHY, 1=FAILED)
   - `worker.last_heartbeat_latency_ms`: Latency of last heartbeat (gauge)

3. **Failover Metrics**:
   - `failover.total`: Total failovers (counter)
   - `failover.last_timestamp`: Time of last failover (gauge)
   - `failover.last_reason`: Reason for last failover (string)
   - `failover.last_duration_ms`: Time from failure detection to completion (gauge)

4. **Synchronization Metrics**:
   - `sync.total`: Total state syncs sent (counter)
   - `sync.latest_epoch`: Latest epoch synced (gauge)
   - `sync.workers_in_sync`: Number of workers synced (gauge)

**Worker-Side Metrics**:

1. **Heartbeat Metrics**:
   - `heartbeat.sent_total`: Total heartbeats sent (counter)
   - `heartbeat.acked_total`: Total heartbeats acknowledged (counter)
   - `heartbeat.timeout_total`: Total heartbeat timeouts (counter)
   - `heartbeat.latency_ms`: Round-trip heartbeat latency (gauge)

2. **Master Reachability**:
   - `master.reachable`: Boolean indicator (gauge, 1=reachable, 0=unreachable)
   - `master.consecutive_failures`: Consecutive master contact failures (gauge)
   - `master.last_contact_age_seconds`: Seconds since last successful master contact (gauge)

3. **Lease Status**:
   - `lease.owner`: Indicates if I own lease (gauge, 1=owner, 0=not owner)
   - `lease.expiry_age_seconds`: Seconds until lease expiry (gauge)
   - `lease.token_matches`: Does my local token match master's? (gauge)

4. **Role Status**:
   - `role`: Current role (enum: STANDBY=0, ACTIVE=1, COORDINATOR=2, FAILED=3)
   - `uptime_seconds`: Time running since startup (gauge)

### Log Levels and Messages

**CRITICAL** (System breaking):
- All workers failed
- Cascading failures detected
- Split-brain scenario (conflicting leases detected)
- Corrupted database state

**ERROR** (Functional impact):
- Worker failure detected
- Master failure detected
- Lease revocation due to timeout
- Failed to assign lease to available worker

**WARNING** (Degradation):
- Heartbeat timeout (< threshold)
- Master contact failure (< threshold)
- Network latency spike

**INFO** (State changes):
- Lease assigned to worker
- Worker health status changed
- Failover completed
- Master recovered
- Fallback election initiated

**DEBUG** (Implementation detail):
- Heartbeat sent/received
- State sync messages
- Database query results
- Epoch comparisons

### Example Log Entries

**Normal startup**:
```
[MASTER] INFO: Initializing cluster with 2 workers
[MASTER] INFO: Assigning initial lease to worker1 (priority: 100)
[MASTER] INFO: Lease assigned: owner_id=1, epoch=1, expiry=1707829875
[WORKER1] INFO: Received lease from master
[WORKER1] INFO: Transitioning: JOINING → ACTIVE
[WORKER2] INFO: Transitioning: JOINING → STANDBY
[INFO] System initialized, ready for operation
```

**Normal heartbeat cycle**:
```
[WORKER1] DEBUG: Sending heartbeat to master
[MASTER] DEBUG: Received heartbeat from worker1, latency=12ms
[WORKER2] DEBUG: Sending heartbeat to master
[MASTER] DEBUG: Received heartbeat from worker2, latency=15ms
```

**Worker failure scenario**:
```
T=15s: No heartbeat from worker1
[MASTER] WARNING: Heartbeat timeout from worker1 (1st failure)
T=20s:
[MASTER] WARNING: Heartbeat timeout from worker1 (2nd failure)
T=25s:
[MASTER] ERROR: Worker1 failed - no heartbeat for 15 seconds
[MASTER] INFO: Revoking lease from worker1
[MASTER] INFO: Assigning lease to worker2
[MASTER] INFO: Lease assigned: owner_id=2, epoch=2
[WORKER2] INFO: Received lease from master
[WORKER2] INFO: Transitioning: STANDBY → ACTIVE
[INFO] Failover completed in 10 seconds
```

**Master failure scenario**:
```
T=15s: Masters heartbeat absent
[WORKER1] WARNING: Master contact failure (1st)
[WORKER2] WARNING: Master contact failure (1st)
T=20s:
[WORKER1] WARNING: Master contact failure (2nd)
[WORKER2] WARNING: Master contact failure (2nd)
T=25s:
[WORKER1] ERROR: Master failed - no contact for 15 seconds
[WORKER1] INFO: Initiating fallback leader election
[WORKER1] INFO: Elected as temporary coordinator (priority: 100)
[WORKER1] INFO: Transitioning: ACTIVE → COORDINATOR
[WORKER2] INFO: Acknowledging worker1 as temporary coordinator
[INFO] Fallback election completed, system continues
```

**Master recovery**:
```
[MASTER] INFO: Started, loading state from database
[MASTER] INFO: Previous state loaded: lease owner=1, epoch=2
[WORKER1] DEBUG: Received master heartbeat (master alive!)
[WORKER1] INFO: Master recovered, releasing coordinator role
[WORKER1] INFO: Transitioning: COORDINATOR → STANDBY
[WORKER1] INFO: Re-syncing state with authoritative master
[INFO] Cluster reintegrated, master authority restored
```

### Monitoring Dashboard Elements

To monitor system health, display:

1. **Cluster Status Panel**:
   - Master: [Status indicator], Last heartbeat: [time], Uptime: [time]
   - Worker1: [Status indicator], Role: [ACTIVE|STANDBY|COORDINATOR], Uptime: [time]
   - Worker2: [Status indicator], Role: [ACTIVE|STANDBY|COORDINATOR], Uptime: [time]

2. **Lease Information**:
   - Current owner: [Worker ID or "UNASSIGNED"]
   - Lease expiry: [time remaining]
   - Epoch: [current value]
   - Last renewal: [time ago]

3. **Failover Statistics**:
   - Total failovers: [count]
   - Last failover time: [time ago]
   - Last failover reason: [reason string]
   - Average failover time: [milliseconds]

4. **Network Latency**:
   - Worker1 ↔ Master: [latency_ms]
   - Worker2 ↔ Master: [latency_ms]
   - Worker1 ↔ Worker2: [latency_ms]

5. **Error Rate**:
   - Heartbeat failures / Heartbeats sent: [percentage]
   - Master contact failures / Contacts attempted: [percentage]
   - Recovery success rate: [percentage]

---

## 12. Limitations of the System

### Design Limitations

**Limitation 1: Fixed Cluster Size**
- System is designed for exactly 3 nodes (1 master, 2 workers)
- Cannot scale to additional workers without redesign
- Cannot operate with just 1 or 2 nodes
- Expansion requires architectural changes

**Limitation 2: No Persistence of Temporary State**
- During master failure, worker temporary coordination state is in-memory only
- If temporary coordinator crashes: state lost, fallback election needed again
- No recovery mechanism for temporary coordinator state
- System assumes temporary role is rarely needed

**Limitation 3: Deterministic Election is Single-Priority**
- All election decisions based purely on priority ID
- No tie-breaking mechanism (but not needed with 2 workers)
- If priorities are misconfigured: wrong node may be selected and never corrected until restart
- No dynamic priority adjustment during runtime

**Limitation 4: Network Partition Results in Split-Brain**
- System cannot prevent split-brain during network partitions
- Only mitigation is voluntary halting by isolated nodes
- Application must handle split-brain data inconsistency post-recovery
- No quorum-based prevention (by design choice)

**Limitation 5: Single Point of Failure During Normal Operation**
- Master failure blocks new lease assignments
- Workers can only operate with cached lease state during master outage
- If all workers fail: complete system loss (no recovery possible)
- Multi-master designs not supported

**Limitation 6: SQLite Limitations**
- SQLite does not support distributed transactions
- No cross-machine consistency guarantees
- Single-writer requirement (only master writes to authoritative state)
- Scaling beyond SQLite requires replacing storage layer

**Limitation 7: No Byzantine Failure Handling**
- System assumes nodes either work correctly or crash
- Corrupted lease data or malicious messages: no detection
- If master's SQLite corrupts: no automatic recovery
- No cryptographic signatures or message authentication

**Limitation 8: Timeout-Based Detection Requires Manual Tuning**
- Heartbeat interval (5s), detection timeout (15s), sync interval (10s)
- Values hardcoded and not adaptive
- Network latency spikes may trigger false failures
- No automatic detection timeout adjustment

### Scalability Limitations

**Limitation 9: Communication Complexity**
- State synchronization is O(n) messages per sync cycle
- Each master sends to each worker per cycle
- At 3 nodes: 2 messages per cycle, negligible
- At 100 nodes: 99 messages per cycle, potential congestion

**Limitation 10: Lease Renewal Does Not Scale**
- Every lease renewal requires master database write
- SQLite write performance: ~100-1000 writes/second limit
- At 3 nodes: acceptable, refresh cycles are 10 seconds apart
- At 1000 nodes: renewal cycle would saturate database

**Limitation 11: Leader Election Requires All Nodes** 
- Fallback election requires knowledge of all worker priorities
- Requires manual configuration of priority IDs
- Scaling leader election to 100 nodes: priorities must be pre-assigned
- No automatic priority discovery mechanism

### Operational Limitations

**Limitation 12: Manual Failure Recovery**
- No automatic restart of failed containers
- Master failure requires manual `docker start master`
- Failed workers don't auto-restart
- Requires external orchestration (e.g., Kubernetes) for auto-recovery

**Limitation 13: No Cross-Datacenter Support**
- All nodes must reside on same Docker network
- No cross-availability-zone deployment model
- Geographic distribution not possible without major redesign
- Assumes co-located infrastructure

**Limitation 14: HTTP-Based Communication Is Not Real-Time**
- REST API calls have 10-second timeout
- Heartbeat latency: typically 10-50ms, but can spike
- Ephemeral port exhaustion possible under high load
- No persistent connections (each request is separate)

**Limitation 15: No Encryption or Authentication**
- All communication sent in plaintext over HTTP
- No verification that nodes are authentic
- Peer nodes implicitly trust each other
- Suitable only for isolated development environments

### Data Consistency Limitations

**Limitation 16: Eventual Consistency Only (Weak Guarantee)**
- State synchronization period is 10 seconds
- Between syncs: replicas may diverge
- Application must tolerate stale reads for 10 seconds
- Strong consistency not guaranteed at any moment

**Limitation 17: Write Loss During Network Partition**
- Writes by isolated node are lost post-recovery
- No conflict resolution, last-write-wins strategy only
- Application must handle data loss transparently
- No write durability guarantee across partitions

**Limitation 18: No Transaction Support**
- Lacks ACID transactions across multiple state updates
- Lease change + worker state change not atomic
- If partial update fails: state may be inconsistent
- Application must assume at-least-once update semantics

### Debugging Limitations

**Limitation 19: Limited Observability Without External Tools**
- No built-in metrics export (Prometheus format)
- No distributed tracing
- Logs only visible through `docker logs` or SQLite queries
- No real-time alerting mechanism

**Limitation 20: Deterministic Failures Hard to Trigger in Testing**
- Failure timing depends on system load and network latency
- Tests may be flaky due to timing-dependent behavior
- 15-second detection timeout hard to keep consistent in integration tests
- No simulated clock for deterministic testing

### Security Limitations

**Limitation 21: No Access Control**
- All HTTP endpoints publicly accessible
- No authentication required for state queries
- Any container on network can falsify metrics
- Master's SQLite accessible to all workers (no isolation)

**Limitation 22: No Audit Trail**
- No cryptographic verification of state changes
- Impossible to detect if state was tampered with
- No timestamped signatures on critical updates
- Log tampering not detectable

**Limitation 23: Replay Attack Vulnerability**
- Old heartbeat messages could be replayed
- No nonce or sequence number validation
- Attacker could keep node "alive" with replayed heartbeats
- Intended only for trusted network environments

### Workload Limitations

**Limitation 24: Dummy Workload Only (By Design)**
- System demonstrates HA mechanics, not real application
- Actual application integration requires significant rework
- No support for distributed transactions in workload
- State mutations during failover must be idempotent

**Limitation 25: No Load Balancing**
- Only one worker executes workload at any time
- Cannot distribute work across multiple workers
- Does not scale performance (one node = bottleneck)
- Designed for availability, not throughput

---

## Summary

This lease-based high availability architecture provides a deterministic, explainable framework for coordinating containerized nodes with automatic failover and leader election. It prioritizes simplicity and debuggability over scalability or advanced features, making it suitable for educational purposes and small-scale deployments. The three-node design demonstrates all core HA concepts: lease-based exclusive access, heartbeat-based failure detection, deterministic election, and state consistency. The system's behavior under all failure scenarios is predictable and fully understandable from first principles.
