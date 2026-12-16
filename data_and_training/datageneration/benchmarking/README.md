# The official benchmark has moved

The official benchmark that lived here (the scorer `evaluate_results.py` and its analyzers, the
production model's runner `run_hub_predictions.py`, the gold annotations, the results of earlier
models, the gold review proposal and the tests) moved, with its history, to its own repository,
`kid2-spot-benchmark`, where it runs next to the end-to-end benchmark. Its `benchmarking/` folder
keeps the same layout, so the old commands work from there:

```
cd ../kid2-spot-benchmark
python -m benchmarking.evaluate_results --key_table_path ... --gold_file_path ... --pred_file_path ...
./bench full                     # the official benchmark on both paths, with the end-to-end sets
```

It no longer needs this repository: the two things it took from `datageneration/` (the descriptor
splitter and the table of spatial terms) were copied into it.
