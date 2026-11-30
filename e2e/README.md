# The end-to-end benchmark has moved

The end-to-end benchmark that lived here (the local stack `stack.sh`, `compose.lodestar.yml`, the
harness `python -m e2e`, the gold set, the cases and their tests) moved, with its history, to its own
repository, `SPOT-benchmark` (`git@github.com:dw-innovation/SPOT-benchmark.git`, cloned as the folder
`kid2-spot-benchmark` next to this one; one command: `./bench quick | full | offline | compare`). Its
`e2e/` folder keeps the same layout, so the commands of the old README work from there:

```
cd ../kid2-spot-benchmark
./bench quick                   # starts the stack, the quick set on both paths, the summary
e2e/stack.sh up                 # the local stack alone (default database: osm_full)
python -m e2e report <run>
```

The stack still builds every service from its sibling checkout (`../kid2-spot-osm-query-api`,
`../kid2-spot-central-nlp-api`, ...). The tests of this repository's own deployment compose are in
`tests/test_compose.py`.
