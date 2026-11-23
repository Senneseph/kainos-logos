# Kainos Table — the D&D module as a product (one container, one port).
#
#   build :  docker build -f deploy/Dockerfile -t kainos-table .
#   run   :  docker run --rm -p 8788:8788 kainos-table
#   open  :  http://localhost:8788        (the PWA; installable in the browser)
#
# Everything the table needs is in the image: the pinned open5e OGC pack,
# the pinned SRD 5.2.1 rulebook, the deterministic engine. No GPU, no API
# key, no network, no database. Campaigns are in-process working state —
# closing the container folds the worlds (each closed run promotes its
# record to the module board first).
#
# Base image: the same pinned python:3.12-slim digest as the developer
# image (root Dockerfile) — the production image never touches :latest.

FROM python:3.12-slim@sha256:2c941e860699f878900b0edc2403613c234d4b32eda3cc9fa7036991a2a63c4a

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# package + data (editable install keeps the repo-relative data/dnd root)
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install -e .

COPY data/dnd ./data/dnd

# the pinned data is verified at module install (a bad pin is not shipped)
RUN python -c "from kainos.dnd import data, rules; data.verify_pack(); \
import hashlib, pathlib; p = pathlib.Path('data/dnd/srd521/SRD_CC_v5.2.1.untouched.md'); \
print('pack ok:', data.DATA.monster_names(cr='1/4')[:1]); \
print('srd ok:', hashlib.sha256(p.read_bytes()).hexdigest()[:12])"

EXPOSE 8788
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8788/health', timeout=4)" || exit 1

# API + PWA on one port; 0.0.0.0 so it is reachable off the host machine.
# LLM (optional narration) is reached at OLLAMA_HOST — point it at wherever
# a local Ollama runs (default http://127.0.0.1:11434).
CMD ["python", "-m", "kainos.dnd.serve", "--host", "0.0.0.0", "--port", "8788"]
