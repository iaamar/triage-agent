const express = require('express');
const { createServer } = require('http');
const { Server } = require('socket.io');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

// Load ../.env into process.env
const envPath = path.join(__dirname, '..', '.env');
if (fs.existsSync(envPath)) {
  fs.readFileSync(envPath, 'utf8').split('\n').forEach(line => {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) return;
    const eq = trimmed.indexOf('=');
    if (eq === -1) return;
    const key = trimmed.slice(0, eq).trim();
    let val = trimmed.slice(eq + 1).trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'")))
      val = val.slice(1, -1);
    if (!process.env[key]) process.env[key] = val;
  });
}

const app = express();
const httpServer = createServer(app);
const io = new Server(httpServer);

const PROJECT_DIR = path.join(__dirname, '..');
const VENV_PYTHON = path.join(PROJECT_DIR, '.venv', 'bin', 'python');

app.use(express.json());
app.use(express.static(path.join(__dirname, 'public')));

// Rime TTS proxy — keeps the API key server-side
app.post('/api/tts', async (req, res) => {
  const RIME_API_KEY = process.env.RIME_API_KEY;
  if (!RIME_API_KEY) return res.status(500).json({ error: 'RIME_API_KEY not set' });

  const { text, speaker = 'lyra' } = req.body;
  if (!text || !text.trim()) return res.status(400).json({ error: 'empty text' });

  try {
    const resp = await fetch('https://users.rime.ai/v1/rime-tts', {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${RIME_API_KEY}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        text,
        speaker,
        modelId: 'mistv2',
        speedAlpha: 1.0,
        reduceLatency: true,
      }),
    });
    if (!resp.ok) {
      const body = await resp.text();
      return res.status(resp.status).json({ error: body.slice(0, 200) });
    }
    const data = await resp.json();
    if (!data.audioContent) return res.status(500).json({ error: 'no audioContent' });
    const buf = Buffer.from(data.audioContent, 'base64');
    res.set('Content-Type', 'audio/mp3');
    res.send(buf);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Commands to run
const services = [
  { id: 'mcp', name: 'MCP Server', command: 'make', args: ['run-mcp'] },
  { id: 'actions', name: 'Action Server', command: 'make', args: ['run-actions'] },
  { id: 'rasa', name: 'Rasa Agentic', command: 'make', args: ['run-rasa-agentic'] },
  { id: 'heartbeat', name: 'Heartbeat', command: 'make', args: ['run-heartbeat'] }
];

const childProcesses = {};

// Keep a rolling buffer of the last N log lines per service so late-joining
// browsers instantly see recent output instead of blank panes.
const MAX_LOG_LINES = 200;
const logBuffers = {};
services.forEach(s => { logBuffers[s.id] = []; });

function pushLog(serviceId, entry) {
  const buf = logBuffers[serviceId];
  if (!buf) return;
  buf.push(entry);
  if (buf.length > MAX_LOG_LINES) buf.shift();
}

function startService(serviceId) {
  const service = services.find(s => s.id === serviceId);
  if (!service) return;

  if (childProcesses[serviceId]) {
    console.log(`[${service.name}] already running.`);
    return;
  }

  // Clear the log buffer when restarting so we don't mix old + new output
  logBuffers[serviceId] = [];

  // Force Python to not buffer stdout/stderr so logs appear immediately
  const env = Object.assign({}, process.env, { PYTHONUNBUFFERED: '1' });

  const child = spawn(service.command, service.args, {
    cwd: PROJECT_DIR,
    env: env
  });

  childProcesses[serviceId] = child;

  child.stdout.on('data', (data) => {
    const text = data.toString();
    console.log(`[${service.name}] ${text.trimEnd()}`);
    const entry = { id: service.id, type: 'stdout', data: text };
    pushLog(service.id, entry);
    io.emit('log', entry);
  });

  child.stderr.on('data', (data) => {
    const text = data.toString();
    // Rasa / MCP / Sanic log everything to stderr; treat it as normal output
    console.log(`[${service.name}] ${text.trimEnd()}`);
    const entry = { id: service.id, type: 'stderr', data: text };
    pushLog(service.id, entry);
    io.emit('log', entry);
  });

  child.on('close', (code) => {
    console.log(`[${service.name}] exited with code ${code}`);
    const entry = { id: service.id, type: 'system', data: `\n--- Process exited with code ${code} ---\n` };
    pushLog(service.id, entry);
    io.emit('log', entry);
    childProcesses[serviceId] = null;
    io.emit('status', { id: service.id, running: false });
  });

  io.emit('status', { id: service.id, running: true });
}

function stopService(serviceId) {
  const child = childProcesses[serviceId];
  if (child) {
    console.log(`Killing service ${serviceId}...`);
    child.kill('SIGINT');
  }
}

const SERVICE_PORTS = { mcp: 8000, actions: 5055, rasa: 5005 };

function killAllServices() {
  // Kill managed child processes
  services.forEach(s => stopService(s.id));

  // Force-kill any orphan processes on known ports
  const ports = Object.values(SERVICE_PORTS).join(',');
  const { execSync } = require('child_process');
  try {
    const pids = execSync(`lsof -ti:${ports} 2>/dev/null`, { encoding: 'utf8' }).trim();
    if (pids) {
      execSync(`kill -9 ${pids.split('\n').join(' ')} 2>/dev/null`);
      console.log(`[Kill All] Force-killed orphan PIDs: ${pids.replace(/\n/g, ', ')}`);
    }
  } catch (e) { /* no orphans */ }

  // Update status for all services
  services.forEach(s => {
    childProcesses[s.id] = null;
    io.emit('status', { id: s.id, running: false });
  });
  console.log('[Kill All] All services stopped.');
}

io.on('connection', (socket) => {
  console.log('Client connected to dashboard');
  socket.emit('init', services.map(s => s.id));

  // Replay buffered logs so the new client sees recent history
  services.forEach(s => {
    socket.emit('status', { id: s.id, running: !!childProcesses[s.id] });
    logBuffers[s.id].forEach(entry => socket.emit('log', entry));
  });

  // Immediately send current DB state
  pollDatabase(socket);

  socket.on('restart', (serviceId) => {
    stopService(serviceId);
    setTimeout(() => {
      startService(serviceId);
    }, 1500);
  });

  socket.on('kill', (serviceId) => {
    stopService(serviceId);
  });

  socket.on('kill-all', () => {
    killAllServices();
  });

  socket.on('fresh-start', () => {
    console.log('[CLEAR] Killing all services...');
    killAllServices();

    // Clear all data files
    const dataDir = path.join(PROJECT_DIR, '.data');
    const filesToDelete = [
      'work_items.db', 'rasa_tracker.db', 'session_memory.json', 'tickets.json'
    ];
    filesToDelete.forEach(f => {
      const p = path.join(dataDir, f);
      if (fs.existsSync(p)) {
        fs.unlinkSync(p);
        console.log(`[CLEAR] Deleted ${f}`);
      }
    });

    // Clear all log buffers
    services.forEach(s => { logBuffers[s.id] = []; });
    lastDbJson = '';
    io.emit('db-state', { tickets: [], plans: [] });

    console.log('[CLEAR] DB cleared. Starting services...');

    // Restart all services after a delay for ports to free
    setTimeout(() => {
      services.forEach(s => startService(s.id));
    }, 2000);
  });
});

console.log('Starting background services...');

services.forEach(service => {
  startService(service.id);
});

// ── Database Poller ──────────────────────────────────────────────────────────
// Reads tickets + runbooks from the SQLite DB and pushes to clients.
// Uses the project's venv Python so sqlite3 is always available.

let lastDbJson = '';  // deduplicate: only emit when data actually changes

function pollDatabase(targetSocket) {
  const script = `
import sqlite3, json, os, sys
db = os.path.join('.data', 'work_items.db')
tickets_file = os.path.join('.data', 'tickets.json')
result = {"tickets": [], "plans": [], "json_tickets": []}

if os.path.exists(db):
    try:
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        result["tickets"] = [dict(r) for r in conn.execute(
            "SELECT id, kind, summary, priority, status, owner, board_column FROM work_items ORDER BY created_at DESC LIMIT 10"
        ).fetchall()]

        # ── FIX: fetch objectives WITH their steps ──────────────────
        objs = [dict(r) for r in conn.execute(
            "SELECT id, title, status, linked_item FROM agent_objectives WHERE status != 'abandoned' ORDER BY created_at DESC LIMIT 10"
        ).fetchall()]
        for obj in objs:
            steps = [dict(s) for s in conn.execute(
                "SELECT step_number, description, status, notes FROM agent_steps WHERE objective_id=? ORDER BY step_number",
                (obj["id"],)
            ).fetchall()]
            obj["steps"] = steps
        result["plans"] = objs
        # ────────────────────────────────────────────────────────────

        conn.close()
    except Exception as e:
        result["db_error"] = str(e)

if os.path.exists(tickets_file):
    try:
        import json as _j
        with open(tickets_file) as f:
            data = _j.load(f)
        for tid, t in list(data.items())[-5:]:
            result["json_tickets"].append({"id": tid, "summary": t.get("summary",""), "status": t.get("status",""), "priority": t.get("priority","")})
    except Exception:
        pass

print(json.dumps(result))
`;

  const child = spawn(VENV_PYTHON, ['-c', script], { cwd: PROJECT_DIR });

  let stdout = '';
  let stderr = '';
  child.stdout.on('data', (d) => stdout += d.toString());
  child.stderr.on('data', (d) => stderr += d.toString());
  child.on('close', () => {
    if (stderr) console.error('[DB Poller ERR]', stderr.trimEnd());
    try {
      const parsed = JSON.parse(stdout);
      const json = JSON.stringify(parsed);
      // If a specific socket was given (initial connection), always send.
      // Otherwise only broadcast when data changed.
      if (targetSocket) {
        targetSocket.emit('db-state', parsed);
      } else if (json !== lastDbJson) {
        lastDbJson = json;
        io.emit('db-state', parsed);
      }
    } catch (e) {
      console.error('[DB Poller] Failed to parse:', stdout.substring(0, 200));
    }
  });
}

setInterval(() => pollDatabase(null), 2000);

// ── Cleanup ──────────────────────────────────────────────────────────────────
process.on('SIGINT', () => {
  console.log('Dashboard stopping. Killing child processes...');
  Object.values(childProcesses).forEach(child => {
    if (child) child.kill('SIGINT');
  });
  process.exit(0);
});

const PORT = 3000;
httpServer.listen(PORT, () => {
  console.log(`\n======================================================`);
  console.log(`🚀 Dashboard running at http://localhost:${PORT}`);
  console.log(`======================================================\n`);
});
