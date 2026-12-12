"""The backend on Modal (SPEC.md, Deployment and Spend Control). `make deploy` runs `modal deploy` on this file.

- **Image:** Python 3.12 with the runtime dependencies from uv.lock (`--no-default-groups`: no dev, extract or
  deploy group), plus the sitescout package.
- **Store:** the Volume `sitescout-data`, mounted read-only at /data and opened once per container. `make
  upload-data` fills it with store.STORE_FILES, and `make examples` adds examples.json.
- **Secret:** `sitescout`, built from .env by `make modal-secret`. It holds the provider key, the Logfire write
  token, the Supabase URL and secret key, IP_HASH_SECRET and, optionally, DAILY_SPEND_CAP_USD. The model and its
  thinking level aren't secret, so they're set here, as Decision 7 chose them.
- **Caller address:** Modal's edge sets the ASGI client to the caller's address and drops any X-Forwarded-For the
  caller sends, so Limits keeps its default forwarded_hops=0 (checked live in Task 21; SPEC.md).
- **CORS:** the Railway site's origin, in CORS_ORIGINS. Only those pages can call the API from a browser.
- **Scale:** at most MAX_CONTAINERS containers of MAX_CONCURRENT requests each, scaled to zero when idle. The spend
  cap bounds model cost; this bounds compute.
"""

from pathlib import Path

import modal

APP_NAME = "sitescout"
VOLUME_NAME = "sitescout-data"
SECRET_NAME = "sitescout"
DATA_MOUNT = "/data"

MODEL = "anthropic:claude-haiku-5-5"  # SPEC.md Decision 7, confirmed 2026-12-11
THINKING = "off"
MAX_CONTAINERS = 2
MAX_CONCURRENT = 20
# A question can take the 25 s wall cap twice (one provider retry), plus the limit checks
REQUEST_TIMEOUT_S = 90
SCALEDOWN_S = 300
# The frontend's origins (Task 26): the Railway site. Not secret; a browser on any other origin is refused.
CORS_ORIGINS: tuple[str, ...] = ("https://solar-site-scout-production.up.railway.app",)

API_DIR = Path(__file__).resolve().parents[1]

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_sync(uv_project_dir=str(API_DIR), extra_options="--no-default-groups")
    .env(
        {
            "SITESCOUT_DATA_DIR": DATA_MOUNT,
            "SITESCOUT_MODEL": MODEL,
            "SITESCOUT_THINKING": THINKING,
            "SITESCOUT_CORS_ORIGINS": ",".join(CORS_ORIGINS),
            "PYDANTIC_AI_NO_BANNER": "1",
        }
    )
    .add_local_python_source("sitescout")
)

app = modal.App(APP_NAME, image=image)
store_volume = modal.Volume.from_name(VOLUME_NAME).read_only()


@app.function(
    volumes={DATA_MOUNT: store_volume},
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    max_containers=MAX_CONTAINERS,
    scaledown_window=SCALEDOWN_S,
    timeout=REQUEST_TIMEOUT_S,
)
@modal.concurrent(max_inputs=MAX_CONCURRENT)
@modal.asgi_app(label=APP_NAME)
def web():
    from sitescout.api import serve

    return serve()
