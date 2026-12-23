#!/usr/bin/env bash
set -euo pipefail

# One-click GitHub repository creator + CI build trigger for SM-P615 One UI 8 + Galaxy AI.
export PATH="/data/user/10/com.agy/files/usr/bin:/data/user/0/com.agy/files/usr/bin:$PATH"
export GIT_CONFIG_NOSYSTEM=1

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO_NAME="${1:-SM-P615-OneUI8-GalaxyAI-Builder}"

cd "$REPO_DIR"
git config --global --add safe.directory "$REPO_DIR" || true

if ! gh auth status >/dev/null 2>&1; then
    echo "ERROR: GitHub CLI (gh) is not authenticated yet. Run: gh auth login --web -h github.com -p https -s repo,workflow"
    exit 1
fi

GH_USER="$(gh api user -q .login)"
FULL_REPO="${GH_USER}/${REPO_NAME}"
echo "Authenticated as GitHub user: ${GH_USER}"

if gh repo view "$FULL_REPO" >/dev/null 2>&1; then
    echo "Repository ${FULL_REPO} already exists; pushing latest verified main branch..."
    git remote remove origin 2>/dev/null || true
    gh auth setup-git
    git remote add origin "https://github.com/${FULL_REPO}.git"
    git push -u origin main --force
else
    echo "Creating public GitHub repository ${FULL_REPO} and pushing main..."
    gh auth setup-git
    gh repo create "$REPO_NAME" --public --source="$REPO_DIR" --remote=origin --push
fi

echo "Triggering GitHub Actions workflow (Build Verified One UI 8 + Galaxy AI ROM for SM-P615)..."
sleep 3
gh workflow run "build-p615-oneui8-galaxyai.yml" \
    --repo "$FULL_REPO" \
    -f STOCK_CSC=EGY \
    -f TARGET_DEVICE=SM-P625 \
    -f TARGET_CSC_OR_URL=ARO \
    -f AI_DONOR_MODEL=SM-X716B \
    -f AI_DONOR_CSC=EUX \
    -f OUTPUT_FILESYSTEM=erofs \
    -f SIM_SLOTS_COUNT=1

sleep 4
echo "=== LIVE BUILD URL ==="
echo "https://github.com/${FULL_REPO}/actions"
gh run list --repo "$FULL_REPO" --limit 1 || true
