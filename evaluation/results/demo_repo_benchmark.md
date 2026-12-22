# RepoSage Demo Repository Benchmark

- **Run ID**: `eval_9274675a326e`
- **Repository**: `demo_repo` @ `sha-9969d1e3`
- **Dataset**: `demo_repo_eval.json`
- **Embedder**: `hash-embed-384`
- **LLM Provider**: `mock/mock-grounded-v1`
- **Top-k**: `5`
- **Created At**: `2026-12-22T11:16:14.595159+00:00`

| Mode | Cases | P@k | R@k | MRR | Citation Validity | Citation Coverage | Abstention Acc | p50 ms | p95 ms |
|------|------:|----:|----:|----:|------------------:|------------------:|---------------:|-------:|-------:|
| `lexical` | 21 | 0.256 | 0.907 | 0.833 | 100.0% | 100.0% | 100.0% | 30.3 | 33.6 |
| `dense` | 21 | 0.244 | 0.880 | 0.917 | 100.0% | 100.0% | 100.0% | 30.3 | 35.3 |
| `hybrid` | 21 | 0.289 | 0.972 | 0.889 | 100.0% | 100.0% | 100.0% | 33.4 | 43.6 |
| `hybrid_graph` | 21 | 0.289 | 0.972 | 0.889 | 100.0% | 100.0% | 100.0% | 36.2 | 40.9 |

## Failures

### `lexical` (3)
- `arch_01`: missing_expected_file (expected=['README.md', 'app/router.py', 'app/routes.py'], retrieved=['app/config.py', 'README.md'])
- `cross_01`: missing_expected_file (expected=['app/routes.py', 'frontend/src/apiClient.ts'], retrieved=['frontend/src/apiClient.ts'])
- `cross_02`: missing_expected_file (expected=['app/router.py', 'frontend/src/apiClient.ts'], retrieved=['frontend/src/apiClient.ts'])

### `dense` (4)
- `flow_01`: missing_expected_file (expected=['app/cloud_client.py', 'app/local_fallback.py', 'app/router.py'], retrieved=['tests/test_router.py', 'app/cloud_client.py', 'README.md'])
- `flow_02`: missing_expected_file (expected=['app/router.py', 'app/safety.py'], retrieved=['app/safety.py', 'frontend/src/apiClient.ts', 'app/routes.py'])
- `cross_02`: missing_expected_file (expected=['app/router.py', 'frontend/src/apiClient.ts'], retrieved=['frontend/src/apiClient.ts', 'README.md', 'app/routes.py'])
- `cross_03`: missing_expected_file (expected=['app/routes.py', 'frontend/src/apiClient.ts'], retrieved=['app/routes.py'])

### `hybrid` (1)
- `cross_02`: missing_expected_file (expected=['app/router.py', 'frontend/src/apiClient.ts'], retrieved=['frontend/src/apiClient.ts', 'README.md'])

### `hybrid_graph` (1)
- `cross_02`: missing_expected_file (expected=['app/router.py', 'frontend/src/apiClient.ts'], retrieved=['frontend/src/apiClient.ts', 'README.md'])


> Measured offline against the indexed snapshot. run_answers=True.
