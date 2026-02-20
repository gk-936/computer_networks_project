#!/bin/bash

# Lease-Based HA System - Operational Scripts

set -e

case "${1:-help}" in
    up)
        echo "Starting HA cluster..."
        docker-compose up -d
        echo "Waiting for containers to be ready..."
        sleep 5
        echo "Cluster started. Containers:"
        docker-compose ps
        ;;
    
    down)
        echo "Stopping HA cluster..."
        docker-compose down
        echo "Cluster stopped"
        ;;
    
    restart)
        echo "Restarting HA cluster..."
        docker-compose restart
        echo "Cluster restarted"
        ;;
    
    logs)
        SERVICE="${2:-all}"
        if [ "$SERVICE" = "all" ]; then
            docker-compose logs -f
        else
            docker-compose logs -f "$SERVICE"
        fi
        ;;
    
    status)
        echo "=== MASTER STATUS ==="
        curl -s http://localhost:5001/status | jq . || echo "Master unreachable"
        
        echo ""
        echo "=== WORKER1 STATUS ==="
        curl -s http://localhost:5002/status | jq . || echo "Worker1 unreachable"
        
        echo ""
        echo "=== WORKER2 STATUS ==="
        curl -s http://localhost:5003/status | jq . || echo "Worker2 unreachable"
        ;;
    
    lease)
        echo "=== CURRENT LEASE ==="
        curl -s http://localhost:5001/lease | jq .
        ;;
    
    fail-worker1)
        echo "Stopping Worker1..."
        docker stop worker1
        echo "Worker1 stopped. Monitoring failover..."
        sleep 20
        bash "$0" status
        ;;
    
    fail-worker2)
        echo "Stopping Worker2..."
        docker stop worker2
        echo "Worker2 stopped. Monitoring failover..."
        sleep 20
        bash "$0" status
        ;;
    
    fail-master)
        echo "Stopping Master..."
        docker stop master
        echo "Master stopped. Workers initiating election..."
        sleep 20
        bash "$0" status
        ;;
    
    recover-worker1)
        echo "Starting Worker1..."
        docker start worker1
        echo "Worker1 started, waiting for recovery..."
        sleep 10
        bash "$0" status
        ;;
    
    recover-worker2)
        echo "Starting Worker2..."
        docker start worker2
        echo "Worker2 started, waiting for recovery..."
        sleep 10
        bash "$0" status
        ;;
    
    recover-master)
        echo "Starting Master..."
        docker start master
        echo "Master started, waiting for recovery..."
        sleep 10
        bash "$0" status
        ;;
    
    partition-worker1)
        echo "Disconnecting Worker1 from network..."
        docker network disconnect ha-network worker1
        echo "Worker1 partitioned. Monitoring behavior..."
        sleep 20
        bash "$0" status
        ;;
    
    heal-partition)
        echo "Reconnecting Worker1 to network..."
        docker network connect ha-network worker1
        echo "Network healed, waiting for recovery..."
        sleep 10
        bash "$0" status
        ;;
    
    db-master)
        echo "=== MASTER DATABASE ==="
        CONTAINER="master"
        echo "Current Lease:"
        docker exec $CONTAINER sqlite3 /data/ha_system.db "SELECT * FROM leases ORDER BY updated_at DESC LIMIT 1;"
        echo ""
        echo "Worker Health:"
        docker exec $CONTAINER sqlite3 /data/ha_system.db "SELECT * FROM worker_health;"
        echo ""
        echo "Recent Failures:"
        docker exec $CONTAINER sqlite3 /data/ha_system.db "SELECT * FROM failure_log ORDER BY timestamp DESC LIMIT 5;"
        ;;
    
    db-worker1)
        echo "=== WORKER1 DATABASE ==="
        docker exec worker1 sqlite3 /data/ha_system.db "SELECT * FROM worker_state WHERE worker_id = 1;"
        ;;
    
    db-worker2)
        echo "=== WORKER2 DATABASE ==="
        docker exec worker2 sqlite3 /data/ha_system.db "SELECT * FROM worker_state WHERE worker_id = 2;"
        ;;
    
    scenario-worker-failure)
        echo "=== SCENARIO: WORKER FAILURE ==="
        echo "Step 1: Check initial status"
        bash "$0" status
        echo ""
        echo "Step 2: Stopping Worker1 (active)..."
        sleep 2
        docker stop worker1
        echo "Step 3: Waiting for master to detect failure (15s)..."
        sleep 18
        echo "Step 4: Checking status after failover"
        bash "$0" status
        echo ""
        echo "Step 5: Recovering Worker1..."
        docker start worker1
        sleep 10
        bash "$0" status
        ;;
    
    scenario-master-failure)
        echo "=== SCENARIO: MASTER FAILURE ==="
        echo "Step 1: Check initial status"
        bash "$0" status
        echo ""
        echo "Step 2: Stopping Master..."
        sleep 2
        docker stop master
        echo "Step 3: Waiting for workers to detect failure (15s)..."
        sleep 18
        echo "Step 4: Checking status (workers in election)"
        bash "$0" status || echo "Master still down, workers should be in coordinator mode"
        echo ""
        echo "Step 5: Recovering Master..."
        docker start master
        sleep 10
        bash "$0" status
        ;;
    
    clean)
        echo "Cleaning up volumes and stopped containers..."
        docker-compose down -v
        echo "Cleanup complete"
        ;;
    
    build)
        echo "Building Docker images..."
        docker-compose build
        echo "Build complete"
        ;;
    
    help|*)
        echo "Lease-Based HA System - Operational Commands"
        echo ""
        echo "Cluster Management:"
        echo "  ./manage.sh up          - Start the HA cluster"
        echo "  ./manage.sh down        - Stop the HA cluster"
        echo "  ./manage.sh restart     - Restart the HA cluster"
        echo "  ./manage.sh build       - Build Docker images"
        echo "  ./manage.sh clean       - Clean volumes and containers"
        echo ""
        echo "Status & Monitoring:"
        echo "  ./manage.sh status      - Show status of all nodes"
        echo "  ./manage.sh lease       - Show current lease"
        echo "  ./manage.sh logs [svc]  - Show logs (master, worker1, worker2, or all)"
        echo ""
        echo "Database Inspection:"
        echo "  ./manage.sh db-master   - Inspect master database"
        echo "  ./manage.sh db-worker1  - Inspect worker1 database"
        echo "  ./manage.sh db-worker2  - Inspect worker2 database"
        echo ""
        echo "Failure Simulation:"
        echo "  ./manage.sh fail-worker1     - Stop Worker1"
        echo "  ./manage.sh fail-worker2     - Stop Worker2"
        echo "  ./manage.sh fail-master      - Stop Master"
        echo "  ./manage.sh recover-worker1  - Start Worker1"
        echo "  ./manage.sh recover-worker2  - Start Worker2"
        echo "  ./manage.sh recover-master   - Start Master"
        echo "  ./manage.sh partition-worker1- Disconnect Worker1 from network"
        echo "  ./manage.sh heal-partition   - Reconnect Worker1 to network"
        echo ""
        echo "Automated Scenarios:"
        echo "  ./manage.sh scenario-worker-failure - Run worker failure scenario"
        echo "  ./manage.sh scenario-master-failure - Run master failure scenario"
        ;;
esac
