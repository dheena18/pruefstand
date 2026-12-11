# CPU stand-in for the on-demand GPU and the block dry run (B1, D1522; infra/gpu/standin/, infra/gpu/rehearse.py).
#   make standin-up                 start the Ollama CPU container (127.0.0.1:21434) and load the tiny models
#   make standin-status             version and completeness check (exit 1 while incomplete)
#   make standin-down [PURGE=1]     remove the container (PURGE=1: also its model directory)
#   make rehearse BLOCK=<n>         run infra/gpu/standin/blocks/block<n>.yaml against the stand-in, under the GPU lock
#                                   (the GPU scripts it calls refuse to run without it); output in $(REHEARSE_OUT)
.PHONY: standin-up standin-status standin-down rehearse

STANDIN := infra/gpu/standin/standin.sh
REHEARSE_OUT ?= .cache/rehearse/block$(BLOCK)

standin-up:
	bash $(STANDIN) up && bash $(STANDIN) load

standin-status:
	bash $(STANDIN) status

standin-down:
	bash $(STANDIN) down $(if $(PURGE),--purge,)

rehearse:
	$(if $(BLOCK),,$(error BLOCK=<n> is required, e.g. make rehearse BLOCK=1))
	pruefstand-lock uv run python infra/gpu/rehearse.py infra/gpu/standin/blocks/block$(BLOCK).yaml --out $(REHEARSE_OUT)
