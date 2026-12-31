-- Records liveness separately from durable job state.
CREATE TABLE worker_heartbeat(id INTEGER PRIMARY KEY CHECK(id=1),updated_at REAL NOT NULL);

