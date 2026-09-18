"""
End-to-end pipeline timing diagnostic.
Measures every step of the troubleshooting flow.
"""
import httpx
import time
import json

BASE = "http://127.0.0.1:8000"

def step(label):
    def deco(fn):
        def wrap(*a, **kw):
            t0 = time.perf_counter()
            try:
                r = fn(*a, **kw)
                dt = (time.perf_counter() - t0) * 1000
                print(f"  [{dt:8.0f}ms] {label}")
                return r
            except Exception as e:
                dt = (time.perf_counter() - t0) * 1000
                print(f"  [{dt:8.0f}ms] {label}  FAILED: {e}")
                raise
        return wrap
    return deco

c = httpx.Client(base_url=BASE, timeout=180.0)

print("=" * 60)
print("PIPELINE DIAGNOSTIC: 'My Wi-Fi keeps disconnecting'")
print("=" * 60)

total_start = time.perf_counter()

# Stage 1: Health
t0 = time.perf_counter()
c.get("/api/health")
print(f"[{(time.perf_counter()-t0)*1000:8.0f}ms] health")

# Stage 2: Start session
print("\n--- Session creation ---")
t0 = time.perf_counter()
r = c.post("/api/troubleshoot/start", json={"problem": "My Wi-Fi keeps disconnecting every few minutes"})
start_ms = (time.perf_counter()-t0)*1000
print(f"[{start_ms:8.0f}ms] POST /troubleshoot/start -> status={r.json()['status']}, step={r.json().get('step') is not None}")
session_id = r.json()["session_id"]

# Stage 3: Device collection
print("\n--- Device collection ---")
t0 = time.perf_counter()
r = c.post(f"/api/troubleshoot/{session_id}/device")
dev_ms = (time.perf_counter()-t0)*1000
dev = r.json()
print(f"[{dev_ms:8.0f}ms] POST /troubleshoot/{{id}}/device")
if dev.get("device_profile"):
    print(f"        OS: {dev['device_profile'].get('operating_system')} {dev['device_profile'].get('os_version')}")
    print(f"        Build: {dev['device_profile'].get('os_build')}")
    print(f"        CPU: {dev['device_profile'].get('cpu_model')}")
    print(f"        RAM: {dev['device_profile'].get('total_memory_bytes')}")

# Stage 4: Get session detail
print("\n--- Get session detail ---")
t0 = time.perf_counter()
r = c.get(f"/api/troubleshoot/{session_id}")
get_ms = (time.perf_counter()-t0)*1000
print(f"[{get_ms:8.0f}ms] GET /troubleshoot/{{id}}")

# Stage 5: Send user response
print("\n--- Send user response (Ollama call) ---")
t0 = time.perf_counter()
r = c.post(f"/api/troubleshoot/{session_id}/respond", json={"response": "It happens about every 5 minutes and reconnects on its own"})
respond_ms = (time.perf_counter()-t0)*1000
resp_data = r.json()
print(f"[{respond_ms:8.0f}ms] POST /troubleshoot/{{id}}/respond -> status={resp_data['status']}")
if resp_data.get('step'):
    print(f"        step: {resp_data['step'].get('step_id')}")
if resp_data.get('diagnosis'):
    print(f"        diagnosis: {resp_data['diagnosis'][:80]}...")

# Stage 6: Run diagnostic if needed
if resp_data['status'] == 'needs_diagnostic':
    diag_id = resp_data.get('diagnostic_id')
    if diag_id:
        print(f"\n--- Running diagnostic: {diag_id} ---")
        t0 = time.perf_counter()
        r = c.post(f"/api/troubleshoot/{session_id}/diagnostic", json={"diagnostic_id": diag_id})
        diag_ms = (time.perf_counter()-t0)*1000
        diag_data = r.json()
        print(f"[{diag_ms:8.0f}ms] POST /troubleshoot/{{id}}/diagnostic -> status={diag_data['status']}")
        if diag_data.get('diagnostic_result'):
            print(f"        diag: {diag_data['diagnostic_result'].get('diagnostic_id')} -> {diag_data['diagnostic_result'].get('status')}")

# Stage 7: Get final session
print("\n--- Final session state ---")
t0 = time.perf_counter()
r = c.get(f"/api/troubleshoot/{session_id}")
final_ms = (time.perf_counter()-t0)*1000
final = r.json()
print(f"[{final_ms:8.0f}ms] GET /troubleshoot/{{id}} (final)")
print(f"        session status: {final['status']}")
print(f"        diagnosis: {final.get('current_diagnosis', '(none)')[:100] if final.get('current_diagnosis') else '(none)'}")
print(f"        proposed_fix: {final.get('proposed_fix', {}).get('name', '(none)') if final.get('proposed_fix') else '(none)'}")

total_ms = (time.perf_counter() - total_start) * 1000
print("\n" + "=" * 60)
print(f"TOTAL PIPELINE: {total_ms:8.0f}ms ({total_ms/1000:.1f}s)")
print(f"  - start:          {start_ms:8.0f}ms")
print(f"  - device:         {dev_ms:8.0f}ms")
print(f"  - get:            {get_ms:8.0f}ms")
print(f"  - respond (LLM):  {respond_ms:8.0f}ms")
print(f"  - final get:      {final_ms:8.0f}ms")
print("=" * 60)

c.close()
