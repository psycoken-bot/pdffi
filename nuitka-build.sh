#!/usr/bin/env bash
# Local Nuitka build script (for development/testing)
# For production Windows builds, use the GitHub Actions workflow.

set -euo pipefail

echo "Building PDF Editor with Nuitka..."

python -m nuitka \
    --standalone \
    --enable-plugin=pyside6 \
    --output-filename=PDFEditor \
    --assume-yes-for-downloads \
    main.py

echo ""
echo "Build complete: main.dist/PDFEditor"
echo "Run with: ./main.dist/PDFEditor"
