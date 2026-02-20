@echo off
REM Lease-Based HA System - Operational Scripts (Windows)

setlocal enabledelayedexpansion

if "%1%"=="" goto :help
if "%1%"=="help" goto :help

if "%1%"=="up" goto :up
if "%1%"=="down" goto :down
if "%1%"=="restart" goto :restart
if "%1%"=="logs" goto :logs
if "%1%"=="status" goto :status
if "%1%"=="lease" goto :lease
if "%1%"=="fail-worker1" goto :fail_worker1
if "%1%"=="fail-worker2" goto :fail_worker2
if "%1%"=="fail-master" goto :fail_master
if "%1%"=="recover-worker1" goto :recover_worker1
if "%1%"=="recover-worker2" goto :recover_worker2
if "%1%"=="recover-master" goto :recover_master
if "%1%"=="partition-worker1" goto :partition_worker1
if "%1%"=="heal-partition" goto :heal_partition
if "%1%"=="db-master" goto :db_master
if "%1%"=="build" goto :build
if "%1%"=="clean" goto :clean

goto :help

:up
echo Starting HA cluster...
docker-compose up -d
echo Waiting for containers to be ready...
timeout /t 5 /nobreak
echo Cluster started. Containers:
docker-compose ps
goto :end

:down
echo Stopping HA cluster...
docker-compose down
echo Cluster stopped
goto :end

:restart
echo Restarting HA cluster...
docker-compose restart
echo Cluster restarted
goto :end

:logs
if "%2%"=="" (
    docker-compose logs -f
) else (
    docker-compose logs -f %2%
)
goto :end

:status
echo === MASTER STATUS ===
curl -s http://localhost:5001/status | jq . || echo Master unreachable
echo.
echo === WORKER1 STATUS ===
curl -s http://localhost:5002/status | jq . || echo Worker1 unreachable
echo.
echo === WORKER2 STATUS ===
curl -s http://localhost:5003/status | jq . || echo Worker2 unreachable
goto :end

:lease
echo === CURRENT LEASE ===
curl -s http://localhost:5001/lease | jq .
goto :end

:fail_worker1
echo Stopping Worker1...
docker stop worker1
echo Worker1 stopped. Monitoring failover...
timeout /t 20 /nobreak
call :status
goto :end

:fail_worker2
echo Stopping Worker2...
docker stop worker2
echo Worker2 stopped. Monitoring failover...
timeout /t 20 /nobreak
call :status
goto :end

:fail_master
echo Stopping Master...
docker stop master
echo Master stopped. Workers initiating election...
timeout /t 20 /nobreak
call :status
goto :end

:recover_worker1
echo Starting Worker1...
docker start worker1
echo Worker1 started, waiting for recovery...
timeout /t 10 /nobreak
call :status
goto :end

:recover_worker2
echo Starting Worker2...
docker start worker2
echo Worker2 started, waiting for recovery...
timeout /t 10 /nobreak
call :status
goto :end

:recover_master
echo Starting Master...
docker start master
echo Master started, waiting for recovery...
timeout /t 10 /nobreak
call :status
goto :end

:partition_worker1
echo Disconnecting Worker1 from network...
docker network disconnect ha-network worker1
echo Worker1 partitioned. Monitoring behavior...
timeout /t 20 /nobreak
call :status
goto :end

:heal_partition
echo Reconnecting Worker1 to network...
docker network connect ha-network worker1
echo Network healed, waiting for recovery...
timeout /t 10 /nobreak
call :status
goto :end

:db_master
echo === MASTER DATABASE ===
echo Current Lease:
docker exec master sqlite3 /data/ha_system.db "SELECT * FROM leases ORDER BY updated_at DESC LIMIT 1;"
echo.
echo Worker Health:
docker exec master sqlite3 /data/ha_system.db "SELECT * FROM worker_health;"
echo.
echo Recent Failures:
docker exec master sqlite3 /data/ha_system.db "SELECT * FROM failure_log ORDER BY timestamp DESC LIMIT 5;"
goto :end

:build
echo Building Docker images...
docker-compose build
echo Build complete
goto :end

:clean
echo Cleaning up volumes and stopped containers...
docker-compose down -v
echo Cleanup complete
goto :end

:help
echo Lease-Based HA System - Operational Commands (Windows)
echo.
echo Cluster Management:
echo   manage.bat up          - Start the HA cluster
echo   manage.bat down        - Stop the HA cluster
echo   manage.bat restart     - Restart the HA cluster
echo   manage.bat build       - Build Docker images
echo   manage.bat clean       - Clean volumes and containers
echo.
echo Status ^& Monitoring:
echo   manage.bat status      - Show status of all nodes
echo   manage.bat lease       - Show current lease
echo   manage.bat logs [svc]  - Show logs (master, worker1, worker2, or all)
echo.
echo Database Inspection:
echo   manage.bat db-master   - Inspect master database
echo.
echo Failure Simulation:
echo   manage.bat fail-worker1      - Stop Worker1
echo   manage.bat fail-worker2      - Stop Worker2
echo   manage.bat fail-master       - Stop Master
echo   manage.bat recover-worker1   - Start Worker1
echo   manage.bat recover-worker2   - Start Worker2
echo   manage.bat recover-master    - Start Master
echo   manage.bat partition-worker1 - Disconnect Worker1 from network
echo   manage.bat heal-partition    - Reconnect Worker1 to network
goto :end

:end
endlocal
