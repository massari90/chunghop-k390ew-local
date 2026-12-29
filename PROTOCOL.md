# K-390EW protocol notes

From one remote, by passing its connection through a computer and comparing what the maker's service sent with what the remote did. All numbers are hex unless they say otherwise.

## The line

The remote opens a TCP connection to `www.chunghop-e.com`, port 326 (decimal), and keeps it open. If the line goes quiet it reconnects.

## Messages

```
FF FF | length (2 bytes, whole message) | nonce (2) | check (4) | type (1) | body
```

| Type | Length | From | Meaning |
|---|---|---|---|
| 00 | 11 | service | Sign-in. Sent about 2 seconds after the remote connects, before the remote has sent anything. |
| 01 | 1C | remote | Answer to the sign-in. Holds the remote's address and network details. Not decoded. |
| 02 | 1A | remote | Current settings, sent right after type 01, with the sign-in's nonce. |
| 09 | 19 | service | Command: one key press plus the settings that should follow it. |
| 0A | 1A | remote | Acknowledgement of a command, with the command's nonce. |
| 0B | 1A | remote | Current settings, repeated from time to time. |
| FF | 0B | both | Keep-alive, about once a minute. The remote echoes it. |

### Command (type 09, 25 bytes)

```
FF FF 00 19 | n0 n1 | c0 c1 c2 c3 | 09 00 | address (6) | code (4) | key | state | fan
```

### Settings from the remote (types 02, 0A, 0B, 26 bytes)

```
FF FF 00 1A | n0 n1 | c0 c1 c2 c3 | type 00 | address (6) | 01 | code' (4) | state | fan | 00
```

`code'` is the command's `code` with its last two bytes swapped: the remote sent `06 56 CD 02`, the service's commands carried `06 56 02 CD`. `02CD` is 717 in decimal, the code set chosen for the air conditioner. I take `06` to be the appliance type. Only this one code set was seen.

### Key

| Key | Button |
|---|---|
| 06 | Louvre step |
| 07 | Swing |
| 09 | Mode |
| 0A | Temperature down |
| 0B | Fan |
| 0C | Temperature up |
| 0D | Power |

### State byte

| Bits | Meaning |
|---|---|
| 7-4 | Temperature minus 16 |
| 3 | Power on |
| 2-0 | Mode: 0 auto, 1 cool, 2 dry, 3 fan, 4 heat (auto, cool and heat confirmed on the unit; dry and fan not checked) |

### Fan byte

| Bits | Meaning |
|---|---|
| 4-3 | Louvre step counter, goes up by one on each step press |
| 2 | Swing on |
| 1-0 | Speed: 0 auto, 1 to 3 |

These layouts may belong to this code set and not to the remote in general.

## Check bytes

Not solved.

This rule gives the right check bytes for 12 of the 16 different commands recorded from the service:

```
c0 = n0 +   n1 + fan + 133
c1 = n0 + 3*n1 + fan + 149
c2 = n0 + 4*n1 + key + fan + 80
c3 = n0 + 5*n1 + key + state + fan + 164      (decimal constants, each result mod 256)
```

The 4 it gets wrong were the louvre and swing presses (keys 06 and 07), all with state `A9`. No other command had those keys or that state. For those the constants were 137, 158, 149 and 79. The remote's own messages carry no key, and most of those with state `A9` also have different constants from the rest, which points at the state byte. So the rule is missing a term.

The recorded commands only covered states `A9` to `D9`. The constants were found on one remote, so I can't tell whether the address is part of the sum.

In practice the remote has acted on commands built with this rule at temperatures and modes the recordings never covered, and reported the new settings back. So either the rule is closer than it looks, or the remote doesn't check these bytes. I haven't sent a deliberately wrong one to find out.

Keep-alives: `c0..c3 = n0 + n1 + 87`, `n0 + 3*n1 + 49`, `n0 + 4*n1 + 113`, `n0 + 5*n1 + 183` fits 6 of the 8 recorded. The code replays recorded ones.

Sign-in: four were recorded. The body is `n0 n1 x y n0 n1`, where `x y` changed each time. The code replays one of them, and the remote has accepted it on every connection so far.

`test_k390ew.py` has the recorded commands, both the ones the rule fits and the ones it doesn't.
