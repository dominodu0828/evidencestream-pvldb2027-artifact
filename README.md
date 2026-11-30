# EvidenceStream supplementary materials (v0.9.3 review)

This repository accompanies the PVLDB 2027 manuscript **EvidenceStream: Coverage-Aware Maintenance of Revisable Spatiotemporal Aggregates**. Public URL: https://github.com/dominodu0828/evidencestream-pvldb2027-artifact.

## Contents

- `paper/`: the v0.9 manuscript, [reviewed v0.9.3 source](paper/delivery_v0.9_20261128/01_Manuscript_EN_v0.9.3_review_20261130.md), [compiled v0.9.3 review PDF](paper/delivery_v0.9_20261128/EvidenceStream_PVLDB2027_v0.9.3_review_20261130.pdf), TeX source, bibliography, PVLDB class/style files, vector figures, editable PowerPoint figure source, and build instructions. The review manuscript preserves the registered title and abstract.
- `source/`: browsable extraction of the implementation source, tests, dependency locks, HLS patch inputs, frozen workloads, experiment protocols, and reproduction scripts. The included `SHA256_MANIFEST.json` preserves the original package manifest. `artifacts/EvidenceStream_Reproducibility_Code_and_Inputs_20261126.zip` is the original source/input package, with its original SHA-256 sidecar.
- `artifacts/evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz`: the frozen 13-workload correctness matrix with complete-output coverage and run evidence; the independent package audit is documented in `evidence/03_RAW_ARCHIVE_DB_AUDIT_20261124.md`, with a local hash-and-member verification receipt.
- `artifacts/EvidenceStream_R7C_Run_Receipts_20261126.zip`: R7C cost, scale-pilot, and formal-scale job receipts, including the per-job plans, measurements, seals, and summaries.
- `evidence/`: independent R7C audit reports, audit JSON, per-job CSVs, medians, and cache audit.
- `paper/delivery_v0.9_20261128/REFERENCE_SOURCES_20261130.md`: source links and access notes for all 18 cited references. Third-party full-text PDFs are not mirrored here unless redistribution rights are verified.
- `SHA256_MANIFEST.json`: checksums for every file in this repository except the manifest itself; `SHA256_MANIFEST.json.sha256` records the manifest checksum.

## Reproduction

Start with `artifacts/EvidenceStream_Reproducibility_Code_and_Inputs_20261126.zip` and its `README_Reproduction.md`. The package documents the Linux x86-64 dependency lock, runtime requirements, frozen inputs, and experiment commands. Reproducing the Feldera runs requires the pinned Feldera runtime and the resource profile documented there; the running cloud instance and its binary are not included.

The correctness archive and R7C receipts preserve the reported frozen-workload checks and measured job records. `evidence/R7C_LOCAL_AUDIT_20261126.md` describes the scope and limits of the independent audit. The local audit did not establish physical power-loss durability or universal performance superiority.

## Scope

The repository contains the materials needed to inspect the implementation, reproduce the published workloads, and review the recorded results and current v0.9.3 manuscript. It excludes rebuildable caches, duplicate review bundles, prior manuscript snapshots, and full cloud-session tarballs; those tarballs include extensive per-process databases and logs beyond the compact result receipts supplied here. The source/input package and every included archive retain their original checksums.

The HLS-derived patch inputs are accompanied by their source and data manifests in the reproducibility package. Cite the HLS product as specified in those manifests.





