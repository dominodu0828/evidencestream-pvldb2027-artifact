# EvidenceStream reproducibility code and inputs

This package contains the Python implementation, adapters, experiment runners, tests, protocols, dependency lock, frozen HLS patch data and masks, V1/V2 correctness workloads, V3 scale workload inputs, and the frozen cost/scale job plan. Original timed outputs, databases, logs, resource samples and sealed job evidence are distributed separately as the R6 base and R7c incremental raw archives; both are needed for the full evidence chain. The cloud instance and built Feldera binary are not included in this source/input ZIP.

Start with `experiments/BENCH_PROTOCOL_V3.md`, `experiments/plans/b2_alignment_scale_v3_20261124_r2/README.md`, and `../R7C_LOCAL_AUDIT_20261126.md` in the project raw_archives directory. `requirements-v3-linux-x86_64.lock` pins the Linux Python environment. Runtime/build versions and hashes are in each archived session's runtime and artifact locks. This source package is for inspection and reconstruction; it is not a one-command runner and rerunning the full matrix requires provisioning the stated Linux/Feldera environment.

Run plan and inputs: `experiments/plans/b2_alignment_scale_v3_20261124_r2/plan.json`, `jobs_plan.csv`, and `raw_archives/received_r6/scale_inputs_r3/`. Results are not mixed across R6 and R7c sessions.
