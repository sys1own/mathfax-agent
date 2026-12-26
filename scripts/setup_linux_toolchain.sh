#!/usr/bin/env bash
# Host prerequisites on Debian/Ubuntu (x86_64 or aarch64): BLAS/LAPACK for Clarabel's sdp-netlib feature,
# CaDiCaL for LRAT proofs, and the pinned Lean toolchain. Run with sudo rights.
set -euo pipefail
sudo apt-get update
sudo apt-get install -y cadical libblas-dev liblapack-dev liblapacke-dev libgfortran-13-dev libgfortran5 libgmp-dev
# Debian's libblas.a already contains the CBLAS symbols netlib-src asks for under the name libcblas.a.
arch_lib="/usr/lib/$(uname -m)-linux-gnu"
sudo ln -sf "${arch_lib}/libblas.a" /usr/local/lib/libcblas.a
if ! command -v elan >/dev/null 2>&1 && [ ! -x "${HOME}/.elan/bin/elan" ]; then
  curl -sSfL https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y --default-toolchain none
fi
"${HOME}/.elan/bin/elan" toolchain install leanprover/lean4:v4.36.0
