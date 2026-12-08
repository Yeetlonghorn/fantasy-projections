# Projections freeze at kickoff

The Owner wants projections to stop moving once a game starts, so in-game odds never leak into pre-game numbers. Later runs copy started games' rows from the last pre-kickoff run (fp_projections.frozen_run_id), and ingest keeps started games' props and lines instead of replacing them. This also preserves honest pre-kickoff predictions for scoring and backtests.
