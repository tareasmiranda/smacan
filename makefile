PORT ?= $(shell ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | head -n1)
PY   ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
MP    = $(PY) -m mpremote connect $(PORT)

.PHONY: deploy run repl ls reset wipe flash

deploy:                       ## upload main.py + reset
	$(MP) fs cp main.py :main.py
	$(MP) reset

run:                          ## run main.py without copying
	$(MP) run main.py

repl:
	$(MP) repl

ls:
	$(MP) fs ls

reset:
	$(MP) reset

wipe:                         ## delete all .py from board
	$(MP) exec "import os; [os.remove(f) for f in os.listdir() if f.endswith('.py')]"

flash:                        ## make flash FW=path/to/firmware.bin
	$(PY) -m esptool --port $(PORT) erase_flash
	$(PY) -m esptool --port $(PORT) --baud 460800 write_flash -z 0x1000 $(FW)