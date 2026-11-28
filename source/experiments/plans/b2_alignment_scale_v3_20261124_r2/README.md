# V3 实验计划 r2，尚未执行

600 正式 jobs 是全部条件可行时的上限，另24 smoke+44规模pilot。新公共日志/HTTP/批量runner、11规模输入均未实现/生成，coverage未运行。先读项目根10号方案与11号执行单。jobs_plan.csv中的PLANNED不代表子进程已启动。r2补充B1 TEMP事务与四方batch策略，r1保留。

本目录已冻结计划文件hash。修改设计要新版本，不能直接改CSV并沿用旧coverage。source_snapshot是规划时现有代码，实际V3实现必须另绑。验证命令：`python scripts/plan_b2_alignment_scale_v3.py --validate-plan experiments/plans/b2_alignment_scale_v3_20261124_r2`。
