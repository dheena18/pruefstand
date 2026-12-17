# embed-e5-cpu (gpu profile, D1328). Included by the root Makefile (-include mk/*.mk).
.PHONY: e5-check

E5_MANIFEST := infra/gpu/vm-cpu-models.yaml

# Checks the SHA-256 of the weights the RUNNING embed-e5-cpu serves against the manifest, inside the container
# (no host port). Needs the service up: make up PROFILES="gpu dev" SERVICES=embed-e5-cpu, or inside make stack-run.
e5-check:
	uv run python scripts/models/tei_sums.py $(E5_MANIFEST) embed-e5-cpu \
	  | $(COMPOSE_BASE) --profile gpu exec -T embed-e5-cpu \
	      sh -c "cd $$(uv run python scripts/models/tei_sums.py $(E5_MANIFEST) embed-e5-cpu --dir) && sha256sum -c -"
