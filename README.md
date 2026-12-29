# chunghop-k390ew-local

Use a Chunghop K-390EW Wi-Fi air conditioner remote on your own network, without the maker's cloud service or phone app.

The remote keeps one TCP connection open to its maker's service and takes commands over it. `k390ew.py` plays the service's part: you point the remote at your own computer, it connects, and you send it key presses.

**Tested on one remote with one Fujitsu split system.** Treat everything here as notes from a single unit. `PROTOCOL.md` says what is known, what is guessed and what is not known.

## What works

- The remote connects and stays connected (sign-in and keep-alive).
- Power, mode, temperature (16 to 30), fan speed, swing and louvre step.
- Reading back the settings the remote says it sent.

The remote only sends infrared. Nothing tells it what the air conditioner is really doing, so if someone uses another remote, the two disagree until the next command.

## Use

Python 3.8 or newer, standard library only.

```python
import time
import k390ew

remote = k390ew.Remote(port=3003, log=print)
remote.start()
while remote.settings is None:   # wait for the remote to connect and report
    time.sleep(1)

remote.set(power=True, mode="cool", temp=24, fan="auto")
print(remote.settings)
```

`python3 k390ew.py` on its own just waits for the remote and prints what it reports.

## Pointing the remote at your computer

The remote's Wi-Fi part is a Hi-Flying HF-LPT220 module. Its second socket ("socket B") is the line to the maker's service. The module takes the manufacturer's documented AT commands over UDP port 48899 on your own network, after the usual search phrase from the module's manual:

```
AT+SOCKB                     show where it connects now (write this down)
AT+SOCKB=TCP,3003,<your computer's IP>
AT+Z                         restart the module
```

To go back, set socket B to the value you wrote down.

On my unit the remote put the setting back to the maker's service whenever its Wi-Fi module restarted, so it has to be set again after a power cut.

While it points at your computer, the maker's app can't reach the remote.

## Tests

```
python3 -m unittest -v
```

The tests use commands recorded from the maker's service, with a made-up device address.

## Not known

- Whether it works on any other K-390EW, or with any other brand of air conditioner.
- The full rule for the four check bytes. See `PROTOCOL.md`.
- How the sign-in message is built. A recorded one is replayed.

If you try it on your unit, an issue saying what happened would help, working or not.

## License

MIT
