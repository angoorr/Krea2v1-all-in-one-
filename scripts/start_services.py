"""Start the upload UI and ComfyUI bootstrap in the same container."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


def services_ready(token):
    try:
        for path, marker in (("/", b"Open JupyterLab"), ("/lab", b"jupyter-config-data")):
            url = f"http://127.0.0.1:8888{path}"
            headers = {"Authorization": f"token {token}"} if path == "/lab" else {}
            with urlopen(Request(url, headers=headers), timeout=2) as page:
                if page.geturl() != url or marker not in page.read():
                    return False
        with urlopen("http://127.0.0.1:8188/", timeout=2) as page:
            if page.headers.get_content_type() != "text/html":
                return False
        with urlopen("http://127.0.0.1:8188/object_info", timeout=5) as response:
            nodes = json.load(response)
    except (URLError, TimeoutError, OSError):
        return False
    expected = set(row['type'] for row in json.loads(Path('/usr/local/share/runpod/nodes.json').read_text()) if row['kind']=='backend')
    missing = expected - nodes.keys()
    if missing:
        raise SystemExit(f"ComfyUI did not register required nodes: {', '.join(sorted(missing))}")
    from discovery import check
    return check(nodes)


def jupyter_command(root):
    return [
        "/opt/jupyter/bin/jupyter-lab",
        "--no-browser",
        "--allow-root",
        "--ServerApp.ip=0.0.0.0",
        "--ServerApp.port=8888",
        "--ServerApp.port_retries=0",
        "--ServerApp.allow_remote_access=True",
        "--ServerApp.log_level=WARN",
        "--ServerApp.extra_services=jupyter_entry",
        f"--ServerApp.root_dir={root}",
    ]


def main():
    env = os.environ.copy()
    legacy_token = env.pop("JUPYTER_TOKEN", "")
    token = env.pop("JUPYTER_PASSWORD", "") or legacy_token
    if not token.strip() or token.lstrip().startswith("{{"):
        raise SystemExit("Set JUPYTER_PASSWORD to a resolved Jupyter credential before starting this image.")

    root = Path(env["COMFYUI_ROOT"])
    (root / "models" / "loras").mkdir(parents=True, exist_ok=True)
    lab_env = env.copy()
    lab_env.pop("CIVITAI_TOKEN", None)
    lab_env.pop("HF_TOKEN", None)
    lab_env.pop("CHARACTER_LORA_URL", None)
    lab_env["JUPYTER_TOKEN"] = token
    services = {}
    stop_requested = False

    def request_stop(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def stop_groups(sig):
        for process in services.values():
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass

    try:
        print("Starting token-protected JupyterLab on port 8888.", flush=True)
        services["JupyterLab"] = subprocess.Popen(jupyter_command(root), env=lab_env, start_new_session=True)
        services["Model installer"] = subprocess.Popen(
            ["/usr/local/bin/start.sh"], env=env, start_new_session=True
        )
        app_env = {key: value for key, value in env.items() if key not in {"CIVITAI_TOKEN", "HF_TOKEN", "CHARACTER_LORA_URL"}}
        services["ComfyUI"] = subprocess.Popen(
            [sys.executable, "main.py", "--listen", "0.0.0.0", "--port", "8188"],
            cwd=root, env=app_env, start_new_session=True,
        )
        started=time.monotonic()
        models_verified = False
        ready = False
        next_check = 0.0
        pending_services={8188:'ComfyUI',8888:'JupyterLab'}
        next_service_check=0.0
        while not stop_requested:
            if pending_services and time.monotonic()>=next_service_check:
                next_service_check=time.monotonic()+3
                for port,label in list(pending_services.items()):
                    path='/lab' if port==8888 else '/'
                    headers={'Authorization':'token '+token} if port==8888 else {}
                    url=f'http://127.0.0.1:{port}{path}'
                    try:
                        with urlopen(Request(url,headers=headers),timeout=.5) as page:
                            if page.geturl()!=url or page.headers.get_content_type()!='text/html':continue
                        print(f'{label} locally reachable at process +{time.monotonic()-started:.1f}s',flush=True)
                        del pending_services[port]
                    except (URLError,TimeoutError,OSError):pass
            for name, process in list(services.items()):
                status = process.poll()
                if name == "Model installer" and status is not None:
                    models_verified = status == 0
                    if not models_verified:
                        print(f"WORKFLOW INCOMPLETE: installer exited {status}. JupyterLab and ComfyUI stay available. Check the FAILED asset log, correct the settings, then restart the container.", flush=True)
                        del services[name]
                        continue
                    print(f"All models verified at process +{time.monotonic()-started:.1f}s",flush=True)
                    del services[name]
                    continue
                if status is not None:
                    print(f"{name} exited with status {status}.", flush=True)
                    if status < 0:
                        return 128 - status
                    return status or 1
            if models_verified and not ready and time.monotonic() >= next_check:
                next_check = time.monotonic() + 5
                ready = services_ready(token)
                if ready:
                    print("Both services passed local browser checks. Open ports 8188 and 8888 in RunPod Connect.", flush=True)
                    print("=== TEMPLATE READY (inside Pod) ===", flush=True)
            time.sleep(0.2)
        return 0
    finally:
        stop_groups(signal.SIGTERM)
        deadline = time.monotonic() + 8
        for process in services.values():
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                break
        stop_groups(signal.SIGKILL)
        for process in services.values():
            process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
