# High Availability System - Demo Guide

## Quick Start

### 1. Start the System

```bash
docker-compose up -d
```

### 2. Access Worker Web Interfaces

Open your browser and navigate to:

- **Worker 1**: http://localhost:5002
- **Worker 2**: http://localhost:5003

The pages auto-refresh every 2 seconds to show real-time status.

## What You'll See

Each worker page displays:
- **Worker ID**: Which worker you're viewing (1 or 2)
- **Status Box**: Shows if worker is ACTIVE (green), STANDBY (gray), or COORDINATOR (yellow)
- **Current Role**: JOINING, STANDBY, ACTIVE, or COORDINATOR
- **Lease Holder**: Which worker currently holds the lease
- **Master Status**: Whether the master node is reachable
- **Workload Count**: Number of workload requests processed
- **Uptime**: How long the worker has been running

## Demonstration Scenarios

### Scenario 1: Normal Operation
1. Start the system: `docker-compose up -d`
2. Open both worker pages side by side
3. **Expected**: Worker 1 shows GREEN (ACTIVE), Worker 2 shows GRAY (STANDBY)
4. Watch the workload count increment on Worker 1

### Scenario 2: Active Worker Failure
1. Stop Worker 1: `docker stop worker1`
2. Watch Worker 2 page
3. **Expected**: Worker 2 transitions from STANDBY to ACTIVE (turns GREEN)
4. Workload count starts incrementing on Worker 2
5. Restart Worker 1: `docker start worker1`
6. **Expected**: Worker 1 returns as STANDBY (GRAY)

### Scenario 3: Master Failure
1. Stop the master: `docker stop master`
2. Watch both worker pages
3. **Expected**: Active worker shows COORDINATOR status (YELLOW)
4. "Master Status" shows "✗ Offline" on both workers
5. Restart master: `docker start master`
6. **Expected**: Workers return to normal operation with master online

### Scenario 4: Full Failover Chain
1. Start with Worker 1 active
2. Stop Worker 1: `docker stop worker1`
3. Worker 2 becomes active
4. Stop Worker 2: `docker stop worker2`
5. Stop master: `docker stop master`
6. Restart Worker 1: `docker start worker1`
7. Worker 1 becomes coordinator (no master available)
8. Restart master: `docker start master`
9. System returns to normal with Worker 1 active

## Monitoring Commands

### View Container Status
```bash
docker ps
```

### View Container Logs
```bash
docker logs -f master
docker logs -f worker1
docker logs -f worker2
```

### Check System Status via API
```bash
# Master status
curl http://localhost:5001/status

# Worker 1 status
curl http://localhost:5002/status

# Worker 2 status
curl http://localhost:5003/status
```

## Cleanup

Stop and remove all containers:
```bash
docker-compose down
```

Remove volumes (clears all data):
```bash
docker-compose down -v
```

## Tips

- Keep both worker browser windows open side-by-side for best demonstration
- The green pulsing effect indicates which worker is actively processing workload
- The page auto-refreshes every 2 seconds, so you'll see changes in real-time
- Lease transitions happen within 15 seconds of failure detection
