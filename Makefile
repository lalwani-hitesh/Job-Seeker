.PHONY: test replay compare serve smoke docker-build
PY ?= python3

test:            ## run all unit tests (stdlib unittest, no installs needed)
	$(PY) -m unittest discover -s tests -t . -v

replay:          ## replay the week trace once
	$(PY) -m jobbroker.replay data/01a_trace.csv

compare:         ## policy comparison + sweeps -> docs/REPLAY_RESULTS.md
	$(PY) -m jobbroker.replay data/01a_trace.csv --compare > docs/REPLAY_RESULTS.md

serve:           ## run the API on :8080 with a local SQLite file
	$(PY) -m jobbroker serve --db broker.db

smoke:           ## start the server, submit a job, restart it, check state survived
	sh deploy/smoke_test.sh

docker-build:
	docker build -t job-broker:dev .
