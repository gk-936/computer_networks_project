# Quick Start Guide

## Prerequisites

- Docker and Docker Compose installed
- `curl` and `jq` (for testing endpoints)
- For Windows: PowerShell with Docker Desktop

## Building the Project

```bash
# Build Docker images
docker-compose build

# Or use the management script
./manage.sh build  # Linux/Mac
manage.bat build   # Windows
```

## Starting the System

```bash
# Start all containers
docker-compose up -d

# Or use the management script
./manage.sh up     # Linux/Mac
manage.bat up      # Windows

# Verify containers are running
docker-compose ps
```

You should see three containers running: `master`, `worker1`, and `worker2`.

## Viewing Logs

```bash
# View all logs
docker-compose logs -f

# View specific service logs
docker-compose logs -f master
docker-compose logs -f worker1
docker-compose logs -f worker2

# Or use management script
./manage.sh logs        # All logs
./manage.sh logs master # Master only
```

## Checking System Status

```bash
# Get status of all nodes
curl http://localhost:5001/status | jq .  # Master
curl http://localhost:5002/status | jq .  # Worker1
curl http://localhost:5003/status | jq .  # Worker2

# Or use management script
./manage.sh status
```

Expected output (all healthy):
```json
{
  "node": "master",
  "status": "ACTIVE",
  "active_lease": {
    "owner_id": 1,
    "expiry_time": 1707829900.0,
    ...
  },
  "workers_health": [
    {"worker_id": 1, "status": "HEALTHY", ...},
    {"worker_id": 2, "status": "HEALTHY", ...}
  ]
}
```

## Testing Failure Scenarios

### Scenario 1: Worker Failure

Worker1 is initially active and owns the lease. When it fails, Worker2 should take over.

```bash
# Terminal 1: Watch logs
docker-compose logs -f

# Terminal 2: Stop Worker1
docker stop worker1

# Expected behavior (in logs after ~15 seconds):
# - Master detects Worker1 failure
# - Master revokes lease from Worker1
# - Master assigns lease to Worker2
# - Worker2 transitions to ACTIVE
```

Verify recovery:
```bash
./manage.sh status  # Should show Worker2 as active
```

Restart Worker1:
```bash
docker start worker1
```

### Scenario 2: Master Failure

When master fails, workers detect it via missing heartbeats and initiate leader election.

```bash
# Terminal 1: Watch logs
docker-compose logs -f

# Terminal 2: Stop Master
docker stop master

# Expected behavior (in logs after ~15 seconds):
# - Worker1 detects: "Master failure detected"
# - Worker1: "Initiating fallback leader election"
# - Worker1: "Elected as temporary coordinator (priority: 100)"
# - Worker2: "Acknowledging Worker1 as temporary coordinator"
# - Worker1 continues executing workload
```

Note: After master is stopped, HTTP endpoints will be unreachable.

Restart Master:
```bash
docker start master

# Expected behavior (in logs):
# - Master loads state from SQLite
# - Workers detect master is alive
# - Workers transition back to normal mode
# - System returns to normal operation
```

### Scenario 3: Network Partition

Simulate a network partition where Worker1 is isolated from the rest.

```bash
# Disconnect Worker1 from network
docker network disconnect ha-network worker1

# Expected behavior (~15 seconds):
# - Master can't reach Worker1
# - Worker1 can't reach master
# - Worker1 initiates election
# - Split-brain: Both might execute (network partition scenario)

# Heal the partition
docker network connect ha-network worker1

# Expected behavior after partition heals:
# - All nodes reconnect
# - Master's authority wins
# - Consistency restored
```

## Database Inspection

View master's database:
```bash
./manage.sh db-master

# Manual query
docker exec master sqlite3 /data/ha_system.db "SELECT * FROM leases;"
```

View worker databases:
```bash
./manage.sh db-worker1
./manage.sh db-worker2
```

## Automated Failure Scenarios

Run complete scenarios with the management script:

```bash
# Worker failure scenario (with recovery)
./manage.sh scenario-worker-failure

# Master failure scenario (with recovery)
./manage.sh scenario-master-failure
```

## Troubleshooting

### Containers won't start

```bash
# Check Docker is running
docker ps

# Check for port conflicts (5001-5003)
netstat -an | grep 500[123]

# Check logs
docker-compose logs

# Rebuild
docker-compose down -v
docker-compose build
docker-compose up -d
```

### Master keeps crashing

```bash
# Check logs
docker logs master

# Verify database permissions
docker exec master ls -la /data/

# Clear data and restart
docker-compose down -v
docker-compose up -d
```

### Workers not communicating

```bash
# Check network
docker network inspect ha-network

# Test DNS resolution
docker exec master ping worker1
docker exec worker1 ping master

# Check ports
docker exec master netstat -an | grep 500
```

## Stopping the System

```bash
# Keep volumes (keep data)
docker-compose down

# Remove everything including volumes
docker-compose down -v

# Or use management script
./manage.sh down
./manage.sh clean  # With volume cleanup
```

## Key Endpoints

**Master (port 5001)**:
- `GET /status` - Cluster status
- `GET /lease` - Current lease info
- `POST /heartbeat` - Receive worker heartbeat

**Workers (ports 5002, 5003)**:
- `GET /status` - Worker status
- `POST /master_heartbeat` - Receive master heartbeat
- `POST /lease_update` - Receive lease assignment
- `POST /sync_state` - Receive state sync

## Performance Metrics

Key timings to observe:

- **Heartbeat Interval**: 5 seconds
- **Detection Timeout**: 15 seconds (3 heartbeat cycles)
- **Lease Renewal**: Every 10 seconds
- **Lease Duration**: 30 seconds
- **State Sync**: Every 10 seconds
- **Failover Time**: ~15-20 seconds
- **Recovery Time**: ~5-10 seconds

## Next Steps

- Read [README.md](README.md) for architecture overview
- Read [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) for detailed technical design
- Experiment with different failure scenarios
- Modify configuration via environment variables
- Integrate with your own application workload
