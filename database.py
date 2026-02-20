import sqlite3
import os
import time
import secrets
from typing import Dict, List, Optional, Tuple

class Database:
    def __init__(self, db_path: str = "/data/ha_system.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_database()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_database(self):
        """Initialize database tables if they don't exist"""
        conn = self.get_connection()
        cursor = conn.cursor()

        # Leases table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS leases (
                lease_id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER,
                start_time REAL NOT NULL,
                expiry_time REAL NOT NULL,
                duration_seconds INTEGER DEFAULT 30,
                renewal_count INTEGER DEFAULT 0,
                epoch INTEGER DEFAULT 1,
                token TEXT UNIQUE,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        ''')

        # Worker health table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS worker_health (
                worker_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'UNKNOWN',
                last_heartbeat REAL,
                last_heartbeat_latency REAL,
                consecutive_failures INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        ''')

        # Failure log table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS failure_log (
                failure_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                failure_type TEXT NOT NULL,
                node_id TEXT,
                description TEXT,
                state_snapshot TEXT
            )
        ''')

        # State synchronization log
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sync_log (
                sync_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                epoch INTEGER,
                target_nodes TEXT,
                success INTEGER DEFAULT 0
            )
        ''')

        # Master state
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS master_state (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at REAL NOT NULL
            )
        ''')

        # Worker state
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS worker_state (
                worker_id INTEGER PRIMARY KEY,
                role TEXT,
                local_epoch INTEGER DEFAULT 0,
                lease_owner INTEGER,
                master_reachable INTEGER DEFAULT 0,
                master_consecutive_failures INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        ''')

        # Ensure only one active lease at a time
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_active_lease 
            ON leases(owner_id) 
            WHERE owner_id IS NOT NULL
        """)
        
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_lease_expiry 
            ON leases(expiry_time)
        """)
        
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_lease_status 
            ON leases(epoch)
        """)
        
        conn.commit()
        conn.close()

    # Lease operations
    def get_current_lease(self) -> Optional[Dict]:
        """Get current active lease with token"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            SELECT * FROM leases 
            WHERE expiry_time > ? AND owner_id IS NOT NULL
            ORDER BY updated_at DESC 
            LIMIT 1
        ''', (now,))
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return None

    def create_lease(self, owner_id: int, duration: int = 30) -> Dict:
        """Create new lease with unique fencing token"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        # Generate unique fencing token
        token = secrets.token_hex(32)  # 64-character random hex
        
        cursor.execute('''
            INSERT INTO leases 
            (owner_id, start_time, expiry_time, duration_seconds, epoch, token, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?, ?)
        ''', (owner_id, now, now + duration, duration, token, now, now))
        
        conn.commit()
        lease_id = cursor.lastrowid
        conn.close()
        
        return self.get_lease_by_id(lease_id)

    def get_lease_by_id(self, lease_id: int) -> Optional[Dict]:
        """Get lease by ID"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM leases WHERE lease_id = ?', (lease_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return None

    def renew_lease(self, lease_id: int, duration: int = 30) -> Dict:
        """Renew existing lease"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            UPDATE leases 
            SET expiry_time = ?, renewal_count = renewal_count + 1, epoch = epoch + 1, updated_at = ?
            WHERE lease_id = ?
        ''', (now + duration, now, lease_id))
        
        conn.commit()
        conn.close()
        
        return self.get_lease_by_id(lease_id)

    def revoke_lease(self, lease_id: int) -> Dict:
        """Revoke lease"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            UPDATE leases 
            SET owner_id = NULL, expiry_time = ?, epoch = epoch + 1, updated_at = ?
            WHERE lease_id = ?
        ''', (now, now, lease_id))
        
        conn.commit()
        conn.close()
        
        return self.get_lease_by_id(lease_id)

    def assign_lease_to_worker(self, worker_id: int) -> Dict:
        """Assign or reassign lease to worker with new token"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        # Generate new token for this assignment
        token = secrets.token_hex(32)
        
        # Try to update existing lease
        cursor.execute('''
            UPDATE leases 
            SET owner_id = ?, start_time = ?, expiry_time = ?, epoch = epoch + 1, 
                renewal_count = 0, token = ?, updated_at = ?
            WHERE expiry_time > ? AND owner_id IS NOT NULL
        ''', (worker_id, now, now + 30, token, now, now))
        
        if cursor.rowcount == 0:
            # Create new lease if none exists or all expired
            cursor.execute('''
                INSERT INTO leases 
                (owner_id, start_time, expiry_time, duration_seconds, epoch, token, created_at, updated_at)
                VALUES (?, ?, ?, 30, 1, ?, ?, ?)
            ''', (worker_id, now, now + 30, token, now, now))
        
        conn.commit()
        conn.close()

    # Worker health operations
    def update_worker_health(self, worker_id: int, status: str, 
                            last_heartbeat: Optional[float] = None,
                            latency: Optional[float] = None):
        """Update worker health status"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        if last_heartbeat is None:
            last_heartbeat = now
        
        cursor.execute('''
            INSERT OR REPLACE INTO worker_health 
            (worker_id, status, last_heartbeat, last_heartbeat_latency, consecutive_failures, created_at, updated_at)
            VALUES (?, ?, ?, ?, 0, COALESCE((SELECT created_at FROM worker_health WHERE worker_id = ?), ?), ?)
        ''', (worker_id, status, last_heartbeat, latency, worker_id, now, now))
        
        conn.commit()
        conn.close()

    def get_worker_health(self, worker_id: int) -> Optional[Dict]:
        """Get worker health status"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM worker_health WHERE worker_id = ?', (worker_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return None

    def get_all_workers_health(self) -> List[Dict]:
        """Get health of all workers"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM worker_health ORDER BY worker_id')
        rows = cursor.fetchall()
        conn.close()
        
        return [dict(row) for row in rows]

    def increment_worker_failures(self, worker_id: int):
        """Increment consecutive failures for worker"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            UPDATE worker_health 
            SET consecutive_failures = consecutive_failures + 1, updated_at = ?
            WHERE worker_id = ?
        ''', (now, worker_id))
        
        conn.commit()
        conn.close()

    def validate_lease_token(self, worker_id: int, token: str) -> Tuple[bool, str]:
        """Validate that worker has correct token for current lease"""
        current_lease = self.get_current_lease()
        
        if not current_lease:
            return False, "No active lease"
        
        if current_lease['owner_id'] != worker_id:
            return False, f"Lease held by worker {current_lease['owner_id']}, not {worker_id}"
        
        if current_lease['token'] != token:
            return False, "Invalid token for lease"
        
        return True, "Token valid"

    # Failure logging
    def log_failure(self, failure_type: str, node_id: str, description: str, state_snapshot: Optional[str] = None):
        """Log a failure event"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO failure_log (timestamp, failure_type, node_id, description, state_snapshot)
            VALUES (?, ?, ?, ?, ?)
        ''', (time.time(), failure_type, node_id, description, state_snapshot))
        
        conn.commit()
        conn.close()

    def get_failure_log(self, limit: int = 10) -> List[Dict]:
        """Get recent failures"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT * FROM failure_log 
            ORDER BY timestamp DESC 
            LIMIT ?
        ''', (limit,))
        
        rows = cursor.fetchall()
        conn.close()
        
        return [dict(row) for row in rows]

    # Master state operations
    def set_master_state(self, key: str, value: str):
        """Set master state value"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            INSERT OR REPLACE INTO master_state (key, value, updated_at)
            VALUES (?, ?, ?)
        ''', (key, value, now))
        
        conn.commit()
        conn.close()

    def get_master_state(self, key: str) -> Optional[str]:
        """Get master state value"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT value FROM master_state WHERE key = ?', (key,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return row[0]
        return None

    # Worker state operations
    def update_worker_state(self, worker_id: int, role: str, local_epoch: int = 0,
                           lease_owner: Optional[int] = None, master_reachable: int = 0):
        """Update worker state"""
        conn = self.get_connection()
        cursor = conn.cursor()
        now = time.time()
        
        cursor.execute('''
            INSERT OR REPLACE INTO worker_state 
            (worker_id, role, local_epoch, lease_owner, master_reachable, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM worker_state WHERE worker_id = ?), ?), ?)
        ''', (worker_id, role, local_epoch, lease_owner, master_reachable, worker_id, now, now))
        
        conn.commit()
        conn.close()

    def get_worker_state(self, worker_id: int) -> Optional[Dict]:
        """Get worker state"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM worker_state WHERE worker_id = ?', (worker_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return dict(row)
        return None
