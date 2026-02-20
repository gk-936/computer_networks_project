# Lease-Based High Availability Architecture for Containerized Systems

## Project Overview

This system implements a lightweight high availability architecture for containerized applications using lease-based coordination. It demonstrates automatic failover, heartbeat-based failure detection, and deterministic leader election when the master fails. The system uses Docker containers communicating over a bridge network with HTTP REST APIs and SQLite for state management.

## Architecture Summary

The system consists of three nodes:

- **Master Node**: Maintains lease state, assigns active workers, and tracks worker health
- **Worker Node 1**: Executes workload, sends heartbeats, participates in leader election
- **Worker Node 2**: Executes workload, sends heartbeats, participates in leader election

### Network Configuration

All containers run on a Docker bridge network (`ha-network`) with fixed hostnames and ports:

- **Master**: `master:5001`
- **Worker 1**: `worker1:5002`
- **Worker 2**: `worker2:5003`

Internal communication uses HTTP REST APIs on designated ports.

### State Management

- **SQLite Database**: Each node maintains a local SQLite database for:
  - Lease state (owner, start time, expiry)
  - Worker health status
  - System coordination state

## Setup Instructions

### Prerequisites

- Docker and Docker Compose installed
- Python 3.9+ (coordination logic runs in containers)
- Linux environment recommended

### Building and Deployment

1. Clone/navigate to the project directory:
   ```bash
   cd computer_networks_project
   ```

2. Create Docker Compose configuration defining all three services

3. Build and start containers:
   ```bash
   docker-compose up -d
   ```

4. Verify containers are running:
   ```bash
   docker ps
   ```

### Verifying System Health

- Check master logs: `docker logs master`
- Check worker logs: `docker logs worker1` and `docker logs worker2`
- Query master status endpoint: `curl http://localhost:5001/status`

## How to Run the System

### Normal Operation

1. Start the system with `docker-compose up -d`
2. Master automatically:
   - Assigns lease to Worker 1 (highest priority fallback)
   - Begins heartbeat monitoring
3. Active worker executes workload and sends periodic heartbeats
4. Master renews lease every 10 seconds
5. System runs continuously with no manual intervention

### Observing System Behavior

Query endpoints to observe state:

- **Master status**: `curl http://localhost:5001/status` - Shows current lease owner and worker health
- **Worker status**: `curl http://localhost:5002/status` - Shows worker state and last heartbeat received from master
- **Database inspection**: SQLite files contain complete state history

## How to Simulate Failures

### Simulating Master Failure

Stop the master container:
```bash
docker stop master
```

Expected behavior:
- Worker 1 detects absence of master heartbeat after 15 seconds
- Worker 1 becomes temporary coordinator
- Worker 2 stops execution
- Worker 1 continues serving requests
- If master restarts, it reclaims coordination

### Simulating Worker Failure

Stop an active worker:
```bash
docker stop worker1
```

Expected behavior:
- Master detects heartbeat timeout after 15 seconds
- Master revokes lease from failed worker
- Master assigns lease to Worker 2
- Worker 2 begins active execution
- If failed worker restarts, it joins standby pool

### Simulating Network Partition

Disconnect a container from the network:
```bash
docker network disconnect ha-network worker1
```

Expected behavior:
- Master loses communication with disconnected worker
- Master marks worker as failed after 15 seconds
- Other workers detect partition and assume coordinator role if needed
- Remaining workers maintain consistency

Reconnect container:
```bash
docker network connect ha-network worker1
```

## Expected Outputs

### Successful Initialization

```
[Master] Initialized with 2 workers
[Master] Assigned lease to worker1 (priority: 100)
[Worker1] Received lease from master
[Worker2] Standby mode
```

### Active Worker Heartbeat

```
[Worker1] Sending heartbeat to master
[Master] Received heartbeat from worker1 at 2026-02-13 10:30:45.123Z
[Worker1] Workload executing: request_id=12345, status=OK
```

### Failover Sequence (Master Failure)

```
[Worker1] Master heartbeat timeout after 15 seconds
[Worker1] Initiating fallback leader election
[Worker1] Selected as coordinator (priority: 100)
[Worker1] Transitioning to active mode
[Worker2] Acknowledging Worker1 as coordinator
[Worker1] Resuming workload execution
```

### Failover Sequence (Worker Failure)

```
[Master] Worker1 heartbeat timeout after 15 seconds
[Master] Marking worker1 as failed
[Master] Revoking lease from worker1
[Master] Assigning lease to worker2
[Worker2] Received new lease from master
[Worker2] Transitioning to active execution
```

### Metrics Output

```
[Metrics] Failover time: 15.2 seconds
[Metrics] Detection time: 3.5 seconds
[Metrics] Recovery time: 2.1 seconds
[Metrics] Total downtime: 20.8 seconds
```

## Operational Notes

- **Lease Duration**: 30 seconds
- **Heartbeat Interval**: 5 seconds
- **Failure Detection Timeout**: 15 seconds
- **Master Heartbeat Interval**: 5 seconds
- **State Sync Interval**: 10 seconds

Monitor logs during operation to verify lease transitions, heartbeats, and failover events.
