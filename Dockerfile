# syntax=docker/dockerfile:1.7
# CUDA 13.0 runtime; PyTorch is pinned to a CUDA 13.0 wheel below.
FROM scratch AS package
COPY scripts/start_services.py /usr/local/bin/start-services.py
COPY scripts/jupyter_entry.py /opt/jupyter/lib/python3.12/site-packages/jupyter_entry.py
COPY scripts/comfy_entry.py /opt/ComfyUI/custom_nodes/runpod_connect_entry.py
COPY workflows/Krea2-Lite.json /opt/ComfyUI/user/default/workflows/Krea2-Lite.json
COPY manifest/assets.json /usr/local/share/runpod/assets.json
COPY scripts/setup_models.py /usr/local/bin/setup-models.py
COPY --chmod=755 start.sh /usr/local/bin/start.sh
COPY scripts/discovery.py /usr/local/bin/discovery.py
COPY manifest/nodes.json /usr/local/share/runpod/nodes.json

FROM nvidia/cuda:13.0.3-base-ubuntu24.04 AS system

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    COMFYUI_ROOT=/opt/ComfyUI \
    VIRTUAL_ENV=/opt/venv \
    CC=/usr/bin/gcc \
    CXX=/usr/bin/g++ \
    PATH=/opt/venv/bin:$PATH \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

ARG COMFYUI_REF=v0.38.0

ARG TORCH_VERSION=2.9.1
ARG TORCHVISION_VERSION=0.24.1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git unzip python3 python3-venv python3-pip \
      build-essential gcc g++ python3-dev util-linux \
      ffmpeg libsndfile1 libgomp1 libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/* \
    && printf 'int main(void) { return 0; }\n' > /tmp/compiler-smoke.c \
    && "$CC" /tmp/compiler-smoke.c -o /tmp/compiler-smoke-c \
    && "$CXX" -x c++ /tmp/compiler-smoke.c -o /tmp/compiler-smoke-cxx \
    && /tmp/compiler-smoke-c && /tmp/compiler-smoke-cxx \
    && rm /tmp/compiler-smoke.c /tmp/compiler-smoke-c /tmp/compiler-smoke-cxx

FROM system AS wheels
RUN python3 -m venv "${VIRTUAL_ENV}" \
    && "${VIRTUAL_ENV}/bin/python" -m pip install --upgrade pip setuptools wheel

RUN --mount=type=bind,source=scripts/split_runtime.py,target=/tmp/split_runtime.py \
    pip install --no-compile --index-url https://download.pytorch.org/whl/cu130 \
      "torch==${TORCH_VERSION}" "torchvision==${TORCHVISION_VERSION}" "torchaudio==${TORCH_VERSION}" \
    && cd /opt/venv && find . -type f -print0 | sort -z | xargs -0 sha256sum > /runtime.SHA256 \
    && find . -printf '%P|%y|%m|%l\n' | sort > /runtime.layout \
    && /usr/bin/python3 /tmp/split_runtime.py

FROM system AS runtime
COPY --from=wheels /opt/venv/ /opt/venv/
COPY --from=wheels /runtime-parts/0/ /opt/venv/
COPY --from=wheels /runtime-parts/1/ /opt/venv/
COPY --from=wheels /runtime-parts/2/ /opt/venv/
RUN --mount=type=bind,from=wheels,source=/runtime.SHA256,target=/tmp/runtime.SHA256 \
    --mount=type=bind,from=wheels,source=/runtime.layout,target=/tmp/runtime.layout \
    cd /opt/venv && find . -printf '%P|%y|%m|%l\n' | sort | diff - /tmp/runtime.layout && sha256sum --quiet -c /tmp/runtime.SHA256 \
    && python -c 'import torch, torchvision, triton; assert torch.version.cuda == "13.0"' && pip check

RUN git clone --depth 1 --branch "${COMFYUI_REF}" \
      https://github.com/Comfy-Org/ComfyUI.git "${COMFYUI_ROOT}" \
    && cd "${COMFYUI_ROOT}" \
    && test "$(git rev-parse HEAD)" = 6b747c0428c343e1417219641db93a4fb7cb69ae && rm -rf .git \
    && printf 'torch==%s\ntorchvision==%s\n' "${TORCH_VERSION}" "${TORCHVISION_VERSION}" > /tmp/torch-constraints.txt \
    && pip install -c /tmp/torch-constraints.txt -r requirements.txt \
    && pip check \
    && python -c 'import sysconfig; from pathlib import Path; from safetensors import safe_open; import torch, triton; assert torch.version.cuda == "13.0"; assert (Path(sysconfig.get_path("include")) / "Python.h").is_file()' \
    && rm /tmp/torch-constraints.txt

RUN --mount=type=bind,source=manifest/providers.json,target=/tmp/providers.json --mount=type=bind,source=scripts/install_nodes.py,target=/tmp/install_nodes.py python /tmp/install_nodes.py && pip check

# Exercise the installed Safetensors reader without a GPU or model download.
RUN python - <<'PY'
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from safetensors import SafetensorError, safe_open

header = b'{"probe":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
data = struct.pack("<Q", len(header)) + header + bytes(4)
with TemporaryDirectory() as folder:
    sample = Path(folder) / "probe.safetensors"
    sample.write_bytes(data)
    with safe_open(str(sample), framework="np") as probe:
        assert probe.keys() == ["probe"]
    sample.write_bytes(data[:-1])
    try:
        with safe_open(str(sample), framework="np"):
            pass
    except SafetensorError:
        pass
    else:
        raise SystemExit("Safetensors accepted a truncated payload.")
PY

# Use an isolated environment so Jupyter dependencies cannot replace ComfyUI packages.
RUN python3 -m venv /opt/jupyter \
    && /opt/jupyter/bin/python -m pip install --no-compile "jupyterlab==4.6.5" "jupyter-server==2.21.1" \
    && /opt/jupyter/bin/python -m pip check \
    && /opt/jupyter/bin/jupyter-lab --version

COPY --from=package / /
RUN bash -n /usr/local/bin/start.sh

# Frontend 1.53.6 can receive extension-generated reactive data when opening a
# workflow tab. Match the exact store and limit the JSON fallback to that copy.
RUN python - <<'PY'
from importlib.metadata import distribution
from pathlib import Path
import hashlib

frontend = distribution("comfyui-frontend-package")
assert frontend.version == "1.53.6", "Re-evaluate the workflow snapshot fix for this frontend"
bundle = Path(frontend.locate_file("comfyui_frontend_package/static/assets/settingStore-DDHzGrHr.js"))
data = bundle.read_bytes()
assert hashlib.sha256(data).hexdigest() == "14eed5e3d1bd25f51ddce87d2df2f57c1afac71cd0aff3ce8a45d5df37aa8cff"
old = b"ensureWorkflowId(structuredClone(t??Hd))"
new = b"ensureWorkflowId((v=>{try{return structuredClone(v)}catch(err){if(err.name!=='DataCloneError')throw err;return JSON.parse(JSON.stringify(v))}})(t??Hd))"
assert data.count(old) == 1
bundle.write_bytes(data.replace(old, new))
PY

WORKDIR ${COMFYUI_ROOT}
EXPOSE 8188 8888
ENTRYPOINT ["/opt/venv/bin/python", "/usr/local/bin/start-services.py"]

FROM runtime AS checked
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/preflight-browsers
RUN pip install playwright && playwright install --with-deps chromium
RUN --mount=type=bind,source=scripts/preflight.py,target=/tmp/preflight.py \
    --mount=type=bind,source=scripts/editor_check.py,target=/tmp/editor_check.py \
    --mount=type=tmpfs,target=/root \
    python /tmp/preflight.py && touch /tmp/browser-check-passed

FROM runtime
COPY --from=checked /tmp/browser-check-passed /usr/local/share/runpod/browser-check-passed
