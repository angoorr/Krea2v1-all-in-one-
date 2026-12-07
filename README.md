# Krea2 Lite for RunPod

Push the extracted repository root, including .github, to main. Build using the provided GitHub Actions workflow. The BUILD_RUNNER repository variable optionally selects a larger Linux builder. Use the published digest from the successful job summary. The original graph is archived byte for byte in workflows/Original.json. The Pod loads workflows/Krea2-Lite.json.

## RunPod settings

| Field | Value |
|---|---|
| Workload / architecture | GPU Pod, Linux amd64 |
| Hardware target | One RTX 4090 24 GB or RTX 5090 32 GB; 64 GB host RAM recommended; CUDA 13 compatible host driver. |
| Image | Copy ghcr.io/<lowercase-owner>/runpod-comfyui-krea2-lite@sha256:<digest> from CI |
| Container start command / Docker arguments | Blank. The image ENTRYPOINT starts both servers and the installer. |
| Container disk | **100 GB**, on the Pod's local container filesystem |
| Volume disk / mount / network volume | 0 GB, leave mount blank, no network volume. Everything lives under /opt/ComfyUI; Pod termination discards it. |
| HTTP ports | 8188,8888 |
| TCP / UDP / SSH ports | Blank |
| JUPYTER_PASSWORD | Required. Select the value of your RunPod Jupyter secret, e.g. `{{ RUNPOD_SECRET_jupyter_password }}`. The launcher maps it to the Lab token. |
| CIVITAI_TOKEN | Required for this stack. Select a secret with access to versions 3431552 and 3481276, e.g. `{{ RUNPOD_SECRET_civitai_token }}`. Other public Civitai sources can use the same credential. |
| CHARACTER_LORA_URL | Optional. Leave unset to skip. For the supplied character use `https://huggingface.co/angoorr/character-loras/resolve/main/mila-volkov.safetensors`. |
| HF_TOKEN | Required only for the private character. Select your repo-scoped read secret, e.g. `{{ RUNPOD_SECRET_hf_token }}`. |
| CHARACTER_LORA_FILENAME / CHARACTER_LORA_SHA256 | Both blank for a normal Hugging Face resolve URL. Optional publication basename and expected digest. |
| MODEL_TRANSFER_TIMEOUT | Optional. Leave blank/unset for the 3600-second installer deadline (omit the variable entirely). |
| JUPYTER_TOKEN | Leave unset. Supported as a legacy alternative for manual authentication. |
| Worker / stream / mirror variables | Leave unset. All enabled files start concurrently. Piece count is automatic. Verified alternate URLs are specified per asset in the manifest. |

The character URL and HF token suffice. The installer resolves the branch to a commit, verifies its LFS identity and publishes `models/loras/character/mila-volkov.safetensors`. Select `character/mila-volkov.safetensors` at #21. A 450–457 MB file gets two connections. Public templates should leave private-character values unset.


## Workflow

The active standard SaveImage #158 saves the final image under output/. ComfyUI can embed its usual workflow and prompt in PNG files. The CivitAI metadata encoder, hash fetcher, notes and custom saver are removed. Source links and loader credits elsewhere on the canvas are preserved. The five fixed LoRAs still come from Civitai and are manually selectable in #21.

The second sampler #109 refines the existing latent. After the original optional filters, #187 loads RealESRGAN_x4plus, #188 applies it in tiles and #189 resizes the result to half with Lanczos. Net output is twice the incoming width and height. Bypass the Real-ESRGAN group to save at the incoming size. The 4x intermediate costs RAM and GPU time. SeedVR2 weights and SageAttention are excluded from the new image. Model evidence, file IDs, SHA-256, bytes and ordered destinations are in manifest/assets.json.

## Capacity and checks

Nine weights total 19.569 GB before the optional character. Conservative disk allowance is (30 GB runtime + 19.569 models + 18.430 transient assembly + 10 GB outputs) × 1.2; a 457 MB character adds 0.914 GB before headroom. Select 100 GB. The ten-minute target depends on scheduling, registry pull and provider throughput. At 335 seconds for downloads, allow 59.8 MB/s aggregate. Watch System logs for image pulls, Container logs for five-second model rates and the TEMPLATE READY marker. The actual public browser and first GPU generation still need a live check.

An anonymous 401 on Useful V5 or Candid Photography means authentication is required. Map CIVITAI_TOKEN to a RunPod secret with download access to both IDs. A zero-offset or resumed request must receive 206 with the exact Content-Range; the installer also validates whole-file hashes before publication. A Jupyter 403 for an invalid token is expected. Use the credential mapped to JUPYTER_PASSWORD for the protected Lab.

## Optional character and incomplete startup

Use the direct Hugging Face file URL in CHARACTER_LORA_URL and a resolved read secret in HF_TOKEN. The installer reads file identity from the HF resolve response, with revision metadata as a fallback. It pins the commit and verifies SHA-256 before publishing. Leave the URL unset to skip the character.

On an installation failure, Container logs identify the failed asset. A character identity error includes a safe validation reason or HTTP status. The supervisor reports WORKFLOW INCOMPLETE and keeps both UIs running. Correct the reported setting and restart the container to retry; verified weights can be reused while the same container disk is retained. If the character is unwanted, unset its URL before restarting. TEMPLATE READY requires all enabled weights and service checks. Updating an image digest can create a fresh container disk, so save any outputs you want to retain before redeploying.
