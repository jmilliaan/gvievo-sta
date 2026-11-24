# CKDZ CK-TP5xxx LAN Communication Protocol

This is a complete, standalone reference for talking to CKDZ CK-TP5162, CK-TP5163 and CK-TP5321 remote IO modules over Ethernet. It assumes no knowledge of the vendor software or of any project that uses these modules. Section 8 has a working Python client.

Written 2026-11-05, updated 2026-11-17. The vendor publishes no documentation of the UDP protocol, so it was reverse-engineered from the vendor's configuration tool and then tested on real modules.

**Read [section 2 (safety rules)](#2-safety-rules) before sending anything to a module.**

## How far to trust each statement

Claims carry one of these labels. Don't treat a lower-confidence label as fact.

| Label | Meaning |
|---|---|
| **[TESTED]** | Observed on real modules: in depth on two CK-TP5163, and by a read-only survey of 8 CK-TP5163 and 7 CK-TP5321. No CK-TP5162 has been tested. |
| **[TOOL]** | Read from the disassembled vendor tool. Never run on hardware. |
| **[DOC]** | Second-hand: notes or code comments in a related project. The vendor datasheet itself was not read for this report. |
| **[OPEN]** | Unknown. See [section 10](#10-open-questions). |

Two kinds of write have been tested: storing a new IP over UDP, on two TP5163 modules (section 7.6), and FC05 on outputs. FC05 was first confirmed by the owner on 2026-11-06 with `_obsolete-code/do_on.py` (DO0 and DO6 of `.10` and `.11`), and has since driven the station's LEDs. The restart command and all other Modbus writes are still [TOOL] or [DOC].

## 1. Overview

The modules are Ethernet digital IO units. A computer reads their inputs (DI) and switches their outputs (DO) over the network.

| Model | Inputs | Outputs |
|---|---|---|
| CK-TP5162 | 16 DI | 16 DO, NPN transistor |
| CK-TP5163 | 16 DI | 12 DO, relay |
| CK-TP5321 | 32 DI | none |

Every module reports its own model name and channel counts (section 7.2), so a program never needs to guess the model.

The modules have two Ethernet ports and can be daisy-chained: a module's second port passes traffic on to the next module. [TESTED] Whether the pass-through still works when a module is unpowered is unknown. [OPEN]

Each module speaks two unrelated protocols:

| Purpose | Protocol | Port | How a module is addressed |
|---|---|---|---|
| Read inputs, switch outputs | Standard Modbus TCP | TCP 502 | Its IP address |
| Find modules, read or change network settings | Vendor UDP protocol ("CK"/"DZ" frames) | Sends to UDP 52685, replies arrive on UDP 52445 | Its 12-byte UID, inside the frame |

Use Modbus TCP for normal IO. Use the UDP protocol to discover modules or set their IP address. It is addressed by UID, which is why it is the intended way to reach a module whose IP is unknown.

Terms used below:

- **UID:** a 12-byte identifier unique to each module.
- **PDU:** the Modbus function code and its data, without any transport wrapper.
- **FC:** Modbus function code, for example FC03 reads registers.
- **Register:** a 16-bit value. Modbus sends the high byte first.

## 2. Safety rules

These modules can be wired to real equipment, so a software mistake can have physical effects.

1. **Reads are safe.** Modbus FC01, FC02 and FC03, and UDP frames carrying FC03, change nothing. [TESTED]
2. **Get explicit human approval before any write.** That covers Modbus FC05, FC06, FC0F and FC10, and any UDP frame carrying FC10. Ask what is wired to the outputs first.
3. **Outputs stay on after your program exits.** Outputs latch, and no watchdog or comm-loss safe state is documented. [DOC] A program must switch off what it switched on, and even then a killed process, power loss or pulled cable can leave outputs on.
4. **Changing an IP can make a module unreachable** over Modbus TCP until the computer is on the matching subnet. Record the UID first. Don't enable or change anything else in the network block.
5. **Restarting a module interrupts its IO.** Outputs reportedly come back cleared after a reboot. [DOC]
6. **Don't write to any register not described in section 7.** Several blocks are poorly understood, and the Modbus TCP port also exposes the configuration registers (section 5).

## 3. Installation used for this report

Addresses here have changed more than once, so **never hard-code them**. The intended module list is `docs/hardware.json`, with `config.json` for the channel names. Search or read each module before acting on it.

On 2026-11-17 the computer was on `192.168.2.5/24` (Windows 11, wired). A read-only Modbus TCP survey of the list found this, before the UDP search below showed that `.12` was answered by two modules:

| Listed type | Model reported | Addresses `192.168.2.x` | Result |
|---|---|---|---|
| 16 DI 12 DO | CK-TP5163 | `.10`, `.11`, `.12`, `.13`, `.22`, `.33`, `.43`, `.53` | All answer, MACs match the list |
| 32 DI | CK-TP5321 | `.21`, `.31`, `.32`, `.41`, `.42`, `.52` | All answer, MACs match the list |
| 32 DI | CK-TP5321 | `.51` | No reply at `.51`: the module was set to `.12`. Fixed the same day; see below |

Every answering module had mask `255.255.255.0`, gateway `192.168.2.1`, DHCP off, and all inputs reading 0.

The two modules used for the in-depth tests:

| | Module 1 | Module 2 |
|---|---|---|
| IP | `192.168.2.10` | `192.168.2.11` |
| Model | `CK-TP5163` | `CK-TP5163` |
| UID | `2567096D2824757A1D772176` | `2567095C2824757A1DFA2176` |
| MAC | `08-2C-14-AC-00-00` | `08-2C-18-46-00-00` |

Their history matters when reading the captures. On 2026-11-05 they were tested on `192.168.2.10` and `.11` with the computer on `192.168.2.50`. They were then moved to `192.168.1.10` and `.11` (section 7.6), with the computer on `192.168.1.5`, and later moved back to `192.168.2.10` and `.11` the same way. Register values, frames and test notes below can show any of these addresses.

**`.51` was on the wrong IP (found 2026-11-17).** It's wired as computer → switch → `.51` → `.52` → `.53`, and `.52` and `.53` answered through it, so its pass-through port worked while nothing answered at `.51`. A UDP search (section 7.7) found it: the CK-TP5321 with MAC `08-2C-19-C7-27-3E`, UID `2567095C2824757A1DFBA176`, reported its own IP as `192.168.2.12`, the same as the STU7-8 CK-TP5163 (`08-2C-1C-A4-00-00`). With the STU links unplugged it was still at `.12`. The computer's ARP entry for `.12` held the TP5163's MAC, so Modbus TCP to `.12` reached that module and the TP5321 stayed hidden. It was on `.51` in button walks on 2026-11-13, so the change came later, by a means not recorded. [TESTED] It was set back to `.51` the same day with the section 7.6 sequence, addressed by its UID, including the restart command; see section 7.6. [TESTED]

## 4. Quick start

Save the code from [section 8](#8-python-client) as `ckdz.py`, then run this read-only check with Python 3.11. Replace the IP with the address of the computer's adapter on the module network.

```python
import ckdz

sock = ckdz.open_config_socket("192.168.2.5")
for device in ckdz.search(sock):
    ip = device["source_ip"]
    print(ip, device["model"], device["uid"].hex(), device["mac"])
    print(ckdz.read_network(sock, device["uid"]))
    print("DI", ckdz.read_inputs(ip, device["inputs"]))
    if device["outputs"]:
        print("DO", ckdz.read_outputs(ip, device["outputs"]))
sock.close()
```

The channel counts come from the module itself, so the same code handles every model.

If `open_config_socket` raises `WinError 10048`, another program holds port 52445. That is usually the vendor tool, so ask whoever is using it to close it. [TESTED]

If nothing is found, check these in order:

1. A cable link and the correct local IP.
2. The module has had time to boot. The vendor tool says 3 to 8 seconds after power-up. [TOOL]
3. The firewall. No rule was needed on the test laptop, but that may differ elsewhere.

On Windows, `python` may be a Microsoft Store stub. Run `python3.11` explicitly. On the Ubuntu station PC, run `python3`.

## 5. Modbus TCP: digital IO

This is ordinary Modbus TCP on port 502, and any standard client works. Addresses start at 0, so DI00 is address 0 and DO0 is coil 0.

| FC | Use | Status |
|---|---|---|
| 02 | Read inputs from address 0 (16 on TP5163, 32 on TP5321) | [TESTED] replies; only value 0 seen |
| 01 | Read outputs, from address 0 | [TESTED] replies; only value 0 seen |
| 03 | Read holding registers | [TESTED] replies |
| 05 | Write one output | [TESTED] |
| 06, 0F | Write register, write several outputs | [DOC] |
| 04 | Not supported | [TESTED] returns exception `84 02` |

Frames as seen on the wire [TESTED]:

```text
Read 16 inputs
  request: 00 01 00 00 00 06 01 02 00 00 00 10
  reply:   00 01 00 00 00 05 01 02 02 00 00
           |tx id| |proto| |len| |u| |f| |n| |data|

Read 16 outputs
  request: 00 02 00 00 00 06 01 01 00 00 00 10
  reply:   00 02 00 00 00 05 01 01 02 00 00
```

Writing an output uses a standard FC05 frame, where a good reply echoes the request. The owner confirmed on 2026-11-06 that `_obsolete-code/do_on.py`, which sends this frame and stops if the echo differs, lights the LEDs on DO0 and DO6 of both modules. The station and its LED tools have used it since:

```text
Switch DO6 on:   00 01 00 00 00 06 01 05 00 06 FF 00
Switch DO6 off:  00 01 00 00 00 06 01 05 00 06 00 00
```

Behaviour to expect:

- **The unit ID is ignored.** Units 0, 1, 2 and 255 all get a reply. [TESTED]
- **Reads aren't limit-checked.** On a 12-output TP5163, reading coil 12, coil 16 or 17 coils all succeeded and returned zeros. You can't detect the channel count by probing, so read it from identity register 21 (section 7.2). [TESTED]
- **Bit order is standard Modbus,** with the first channel in the least significant bit of the first data byte. This comes from the standard. The owner confirmed the station's buttons and LEDs on the real modules on 2026-11-06, using this project's channel mapping, and button walks on both models have seen real presses on the expected inputs since. [TESTED]
- **Word registers:** holding `0x20` is reportedly the DO word and `0x22` the DI word. [DOC] They read 0 here, which doesn't prove it. Registers `0x20` to `0x22` all read successfully. [TESTED]
- **Configuration registers are also readable here.** FC03 reads the whole identity block (`0xA000`, 35 registers) and the start of the Ethernet block (`0xA100`), with the same values as over UDP, on both the TP5163 and the TP5321. [TESTED] So any Modbus TCP program can identify a module and its channel counts without UDP; see `read_identity` in section 8. Whether these registers can be written this way is unknown. Don't try without approval.
- **Factory default address** is reportedly `192.168.1.30:502`. [DOC]

## 6. UDP protocol: frames and transport

### 6.1 Transport

| Behaviour | Status |
|---|---|
| Modules listen on UDP 52685, and replies come from that port | [TESTED] |
| Modules accept a request sent to `255.255.255.255`, the subnet broadcast, or the module's own IP | [TESTED] |
| Search and read work across subnets: a computer on `192.168.2.50` found and read a module on `192.168.1.10`. The reply's source IP is the module's address | [TESTED] |
| Replies are **broadcast**, not sent directly to the requester | [TESTED] |
| Replies always go to **port 52445**, whatever port the request came from | [TESTED] |
| While open, the vendor tool holds port 52445 on every adapter, including Wi-Fi and `127.0.0.1`, and another program's plain bind fails | [TESTED] |
| The vendor tool sends everything to `255.255.255.255` from those sockets | [TOOL] |

How the two reply results were established: with a socket listening on 52445 and the request sent from a different port, all replies arrived on 52445 and none on the sending port. With two sockets sharing 52445 through `SO_REUSEADDR`, both received every reply, which only happens for broadcasts. A control broadcast confirmed the method works.

So **you must listen on 52445, even if you send from elsewhere.** Replies aren't private: any program on the network listening on that port sees them, so filter by UID.

### 6.2 Request frame

| Offset | Size | Content |
|---|---|---|
| 0 | 3 | `43 4B 00` ("CK\0") |
| 3 | 12 | Target UID. Twelve `FF` bytes means every module |
| 15 | 1 | PDU length |
| 16 | n | PDU: `01`, then a Modbus function and its data, with no Modbus CRC |
| 16+n | 2 | Checksum, high byte first |

PDU forms: the leading `01` is the slave ID, and the vendor tool always uses 1.

```text
Read:   01 03 addrHi addrLo countHi countLo
Write:  01 10 addrHi addrLo countHi countLo byteCount data...
```

Search frame, the same for every module [TESTED]:

```text
43 4B 00 FF FF FF FF FF FF FF FF FF FF FF FF 06 01 03 A0 00 00 23 C2 26
```

### 6.3 Checksum

The checksum is a vendor algorithm over every byte before it, and it is not a Modbus CRC. Algorithm from [TOOL], and confirmed by real replies. [TESTED]

```python
def checksum(data):
    total = (len(data) + 0x5A33) & 0xFFFF
    mixed = (len(data) ^ 0x5A33) & 0xFFFF
    for byte in data:
        total = (total + byte) & 0xFFFF
        mixed ^= total
    return (total + mixed) & 0xFFFF
```

**It is weak.** Different frames can share a checksum. For module 1's UID, the commit and restart frames in section 7 both end in `62 21`, although they do different things. Never use the checksum to tell frames apart, and don't rely on it to catch corruption.

### 6.4 Reply frame

| Offset | Size | Content |
|---|---|---|
| 0 | 3 | `44 5A 00` ("DZ\0") |
| 3 | 12 | UID of the replying module (never the wildcard) |
| 15 | 1 | Length of the echoed request PDU, r |
| 16 | r | Echo of the request PDU |
| 16+r | 1 | Length of the response PDU, s |
| 17+r | s | Response PDU: `01 03 byteCount data...` |
| 17+r+s | 2 | Checksum, high byte first |

The real reply to a search, from module 1 [TESTED]:

```text
44 5A 00                                 "DZ\0"
25 67 09 6D 28 24 75 7A 1D 77 21 76      UID
06                                       echoed request length
01 03 A0 00 00 23                        echoed request
49                                       response length (73)
01 03 46                                 slave, FC03, 70 data bytes
55 00 44 5A                              regs 0-1
43 4B 2D 54 50 35 31 36 33 00 00 00 00 00 00 00   regs 2-9: "CK-TP5163"
00 01 03 38 0D AB 25 11 16 99 2D 30      regs 10-15
00 00 00 90                              regs 16-17: capabilities
00 00 00 00 00 00 10 0C 00 00 00 00 00 00 00 00   regs 18-25
25 67 09 6D 28 24 75 7A 1D 77 21 76      regs 26-31: UID
08 2C 14 AC 00 00                        regs 32-34: MAC
BB 72                                    checksum
```

A successful write gets the same layout, with a response PDU of `01 10 addrHi addrLo countHi countLo`. The real reply to a commit, from module 1 [TESTED]:

```text
44 5A 00 25 67 09 6D 28 24 75 7A 1D 77 21 76 09 01 10 05 1F 00 01 02 5A 51 06 01 10 05 1F 00 01 BB 96
```

Error handling [TOOL]: a response with function `0x83` is a failed read, and `0x90` or `0x86` is a failed write. The tool silently drops a datagram with a bad checksum or wrong header. It also accepts several request and response pairs in one datagram, though only single pairs have been seen.

## 7. UDP protocol: registers and changing an IP

### 7.1 Register blocks

| Address | Count | Contents | Status |
|---|---|---|---|
| `0xA000` | 35 | Identity | [TESTED] read |
| `0xA100` | 27 | Ethernet settings | [TESTED] read and write |
| `0x051F` | 1 | Command register | [TESTED] commit, [TOOL] restart |
| `0x0515` | 10 | Serial settings | [TOOL] |
| `0xA200` | 4 | Read by the tool when a `0x70` capability bit is set; possibly CAN settings | [TOOL], meaning doubtful (section 7.2) |
| `0xA300` | 15 | Probably MQTT settings | [TOOL], meaning inferred |
| `0xA400`, `0xA500`, `0xA600` | 120 each | Probably MQTT strings | [TOOL], meaning inferred |

### 7.2 Identity block, `0xA000`

The TP5163 column is the full block from two modules; unnamed values were identical on both. For the TP5321 only the values shown were recorded.

| Register | Meaning | TP5163 | TP5321 |
|---|---|---|---|
| 0 | Unnamed | `5500` | not recorded |
| 1 | Magic number; the tool rejects other values | `445A` | not recorded |
| 2 to 9 | Model name, ASCII, 16 bytes, null padded | `CK-TP5163` | `CK-TP5321` |
| 10 | Layout version; the tool only parses version 1 | `0001` | not recorded |
| 11 to 15 | Unnamed | `0338 0DAB 2511 1699 2D30` | not recorded |
| 16 to 17 | Capability mask, 32 bits (see below) | `0000 0090` | `0000 00A0` |
| 18 to 20 | Unnamed | `0000 0000 0000` | not recorded |
| 21 | **Channel counts:** high byte = inputs, low byte = outputs | `100C` (16 in, 12 out) | `2000` (32 in, 0 out) |
| 22 to 25 | Unnamed | all `0000` | not recorded |
| 26 to 31 | UID, the same bytes used in frames | device-specific | device-specific |
| 32 to 34 | MAC, matches the module's ARP entry and the module list | device-specific | device-specific |

Register 21 matches the real channel counts on 15 modules of two models, read over Modbus TCP and again over UDP on 2026-11-17. [TESTED] No TP5162 has been read; it should show `1010`.

Capability mask: the vendor tool tests `0x0F` to decide whether to read serial settings, `0x70` for the block it treats as CAN, and `0x80` for Ethernet. [TOOL] Only bit `0x80` is clearly understood. The TP5163 sets `0x10` and the TP5321 sets `0x20`, both inside the `0x70` group, so the "CAN" name is doubtful and those bits may mark the model family instead. [OPEN]

MAC pattern seen: TP5163 MACs end in `00:00`, TP5321 MACs end in `27:xx`. Don't rely on it; read the model name.

### 7.3 Ethernet block, `0xA100`

| Register | Meaning | Module 1 value, before the IP change |
|---|---|---|
| 0 | Layout version; must be 1 | `0001` |
| 1 | Flags, meaning unknown ([OPEN]). The tool always writes 3, yet it still reads 1 after writing 3 and rebooting | `0001` |
| 2 | DHCP, 0 off and 1 on | `0000` |
| 3 to 4 | IP | `0A02 A8C0` (192.168.2.10) |
| 5 to 6 | Subnet mask | `00FF FFFF` |
| 7 to 8 | Gateway | `0102 A8C0` (192.168.2.1) |
| 9 to 10 | DNS 1 | `0101 A8C0` (192.168.1.1) |
| 11 to 12 | DNS 2 | `7272 7272` (114.114.114.114) |
| 13 to 26 | Read as 0, and the tool writes 0 | all `0000` |

### 7.4 IP address encoding

**The octets are not in the order you'd expect.** The first octet is the low byte of a little-endian 32-bit value, and the high word is sent first. [TESTED]

| Address | Register pair | Bytes on the wire |
|---|---|---|
| `192.168.1.30` | `1E01 A8C0` | `1E 01 A8 C0` |
| `192.168.2.10` | `0A02 A8C0` | `0A 02 A8 C0` |
| `255.255.255.0` | `00FF FFFF` | `00 FF FF FF` |

Reading an address from the wire: for `0A 02 A8 C0`, take the bytes as `octet4 octet3 octet2 octet1`, giving `192.168.2.10`.

### 7.5 Command register, `0x051F`

| Value | Meaning |
|---|---|
| `0x5A51` | Commit. The tool sends it automatically after writing the Ethernet block |
| `0x5AA2` | Restart. The tool shows "device about to restart, reconnect later" |

Both use FC10. Commit is [TESTED]: it was acknowledged and the settings survived a power cycle. Restart is [TESTED] on one CK-TP5321 on 2026-11-17: it was acknowledged with `01 10 05 1F 00 01`, and the module answered on its new IP about 10 s later, with no power cycle.

### 7.6 Changing an IP address

This sequence moved two TP5163 modules from `192.168.2.x` to `192.168.1.x` and back. [TESTED] **Get human approval before running it** (section 2).

1. **Search.** Broadcast a read of `0xA000` with the wildcard UID, then collect replies for 1400 ms.
2. **Read the block.** Read `0xA100` by UID for the chosen module and keep the values as a record.
3. **Write all 27 registers** of `0xA100` by UID: reg 0 = 1, reg 1 = 3, reg 2 = 0, then IP, mask, gateway, DNS 1, DNS 2, and regs 13 to 26 = 0. Wait for the write reply (section 6.4).
4. **Commit.** Write `0x5A51` to `0x051F`, and wait for the write reply.
5. **Reboot.** Send `0x5AA2` to `0x051F`, as the vendor tool does ([TESTED] on a TP5321, 2026-11-17), or power cycle the module (how the 2026-11-05 test did it).
6. **Verify.** About 10 seconds after power-up, search again and read `0xA100`. This works before the computer has moved to the new subnet.

Things to know about this sequence:

- **A readback before the reboot still shows the old values.** This is normal, because the block reports the running settings until the module reboots. Don't treat it as a failed write or write again.
- **Change the gateway too.** The old one won't be on the new subnet.
- **The computer needs an address on the new subnet** for ping and Modbus TCP. UDP search doesn't need it.
- **Test one module first.** Confirm it after its reboot before writing the others.
- The old IP isn't sent. The UID alone selects the module.
- Reg 1 reads 1 before and after writing 3, and writing it had no visible effect. Its meaning is still unknown. [OPEN]
- The vendor tool always turns DHCP off, even if its checkbox is ticked. [TOOL]
- Both writes were sent with the computer on the module's old subnet. Writing from a different subnet is untested.

Frames for module 1 (UID `2567096D2824757A1D772176`), setting `192.168.1.10`, mask `255.255.255.0`, gateway `192.168.1.1`, DNS `192.168.1.1` and `114.114.114.114`. The write and commit were really sent, and the restart was **computed and never sent**:

```text
Write 0xA100 (79 bytes):
43 4B 00 25 67 09 6D 28 24 75 7A 1D 77 21 76 3D 01 10 A1 00 00 1B 36 00 01 00 03 00 00 0A 01 A8 C0 00 FF FF FF 01 01 A8 C0 01 01 A8 C0 72 72 72 72 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 6C 87

Commit:
43 4B 00 25 67 09 6D 28 24 75 7A 1D 77 21 76 09 01 10 05 1F 00 01 02 5A 51 62 21

Restart:
43 4B 00 25 67 09 6D 28 24 75 7A 1D 77 21 76 09 01 10 05 1F 00 01 02 5A A2 62 21
```

The sequence also works on a TP5321. [TESTED] On 2026-11-17 the module with UID `2567095C2824757A1DFBA176` was moved from `192.168.2.12` to `192.168.2.51`: search, read `0xA100` (kept as the record), write with mask, gateway and DNS unchanged, commit, then the restart command. Each write was acknowledged, and 10 s later search, `0xA100`, Modbus TCP and `read_identity` all showed it on `.51`. The computer stayed on `192.168.2.5`, the module's subnet.

If the network route fails, the vendor tool also supports USB, using Modbus RTU over a serial port with what appears to be the same register map. This was not traced in detail. [TOOL]

### 7.7 Finding a module that doesn't answer at its expected IP

1. **Search over UDP** (section 4, or the vendor tool's Search button). A search finds every module on the network segment whatever its IP, because the request and replies are broadcast. It worked across subnets in testing. [TESTED]
2. **Match the reply by MAC or UID** against the module list. A reply's source IP is the module's current address.
3. **If it answers,** it's on an unexpected IP. Read `0xA100`, then change the IP back with approval (section 7.6). The computer doesn't need to be on the module's subnet for the search and read.
4. **If it doesn't answer at all,** check power and its link lights. A module whose pass-through port still carries traffic for modules behind it is at least partly working, but its own processor may be hung. A power cycle is the next step.

The ARP table can also help: an unlisted MAC starting `08-2C` is a CKDZ module the computer has talked to recently.

## 8. Python client

Python 3.11, standard library only. Save this as `ckdz.py`. It was run against the two TP5163 modules on Windows under Python 3.11, including the frames from `set_network_frames` and the commit frame from `command_frame`. `write_output` and the restart frame have never been run against a module. `set_network_frames` and `command_frame` only build frames, and sending them is left to the caller.

Changed 2026-11-17: `read_identity`, the `inputs`/`outputs` fields from `search`, and the required `count` argument of `read_inputs` and `read_outputs`. All were run that day against the TP5321 on `.51`. [TESTED]

```python
"""CKDZ CK-TP5xxx LAN client. Python 3.11, standard library only.

Read functions are safe. The write_* and *_frame helpers change device state:
see "Safety rules" before using them.
"""
import socket
import struct
import time

CONFIG_PORT = 52685          # device listens here (UDP)
SOURCE_PORT = 52445          # the vendor tool sends from here (UDP)
MODBUS_PORT = 502            # digital IO (TCP)
WILDCARD_UID = b"\xff" * 12  # every device answers

REG_IDENTITY, IDENTITY_COUNT = 0xA000, 35
REG_NETWORK, NETWORK_COUNT = 0xA100, 27
REG_COMMAND = 0x051F
CMD_COMMIT, CMD_RESTART = 0x5A51, 0x5AA2


# ---- UDP config protocol: encoding -------------------------------------------

def checksum(data):
    """Vendor checksum over every byte before it. Not a Modbus CRC."""
    total = (len(data) + 0x5A33) & 0xFFFF
    mixed = (len(data) ^ 0x5A33) & 0xFFFF
    for byte in data:
        total = (total + byte) & 0xFFFF
        mixed ^= total
    return (total + mixed) & 0xFFFF


def build_frame(uid, pdu):
    """Request frame: b"CK\\0", 12-byte UID, PDU length, PDU, checksum high byte first."""
    body = b"CK\0" + uid + bytes([len(pdu)]) + pdu
    return body + struct.pack(">H", checksum(body))


def read_pdu(address, count):
    return struct.pack(">BBHH", 1, 0x03, address, count)


def write_pdu(address, values):
    data = b"".join(struct.pack(">H", v) for v in values)
    return struct.pack(">BBHHB", 1, 0x10, address, len(values), len(data)) + data


def ip_to_regs(text):
    """'192.168.2.10' -> [0x0A02, 0xA8C0]: first octet is the LOW byte of the u32."""
    value = int.from_bytes(bytes(int(o) for o in text.split(".")), "little")
    return [value >> 16, value & 0xFFFF]


def regs_to_ip(high, low):
    return ".".join(str(b) for b in ((high << 16) | low).to_bytes(4, "little"))


def parse_reply(datagram):
    """Validate a b"DZ\\0" reply. Returns uid, request PDU and response PDU, or raises ValueError.

    Handles the first request/response pair only. The vendor tool accepts several in one
    datagram, but only single pairs have been observed.
    """
    if len(datagram) < 20 or datagram[:3] != b"DZ\0":
        raise ValueError("not a DZ frame")
    if checksum(datagram[:-2]) != struct.unpack(">H", datagram[-2:])[0]:
        raise ValueError("bad checksum")
    request_len = datagram[15]
    response_at = 16 + request_len
    response_len = datagram[response_at]
    return {
        "uid": datagram[3:15],
        "request": datagram[16:response_at],
        "response": datagram[response_at + 1:response_at + 1 + response_len],
    }


def response_registers(response):
    """[slave, 0x03, byte_count, data...] -> list of 16-bit registers."""
    if response[1] & 0x80:
        raise ValueError(f"device exception {response.hex(' ')}")
    return [v[0] for v in struct.iter_unpack(">H", response[3:3 + response[2]])]


# ---- UDP config protocol: read-only operations --------------------------------

def open_config_socket(local_ip, port=SOURCE_PORT):
    """UDP socket on the port replies arrive at. Windows: pass the adapter's IP. Linux: pass ""."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind((local_ip, port))
    return sock


def collect(sock, wait_s):
    """Every valid reply that arrives within wait_s, as (source_ip, parsed reply)."""
    replies = []
    deadline = time.monotonic() + wait_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return replies
        sock.settimeout(remaining)
        try:
            datagram, source = sock.recvfrom(2048)
        except socket.timeout:
            return replies
        except OSError:      # Windows reports an ICMP port-unreachable this way
            continue
        try:
            replies.append((source[0], parse_reply(datagram)))
        except ValueError:
            pass             # malformed datagrams are dropped, as the vendor tool does


def decode_identity(regs):
    """The 35 identity registers -> dict, or None if the magic number is wrong."""
    if regs[1] != 0x445A:
        return None
    return {
        "model": b"".join(struct.pack(">H", r) for r in regs[2:10]).rstrip(b"\0").decode("ascii"),
        "capabilities": (regs[16] << 16) | regs[17],
        "inputs": regs[21] >> 8,
        "outputs": regs[21] & 0xFF,
        "uid": b"".join(struct.pack(">H", r) for r in regs[26:32]),
        "mac": b"".join(struct.pack(">H", r) for r in regs[32:35]).hex("-"),
    }


def search(sock, wait_s=1.4, destination="255.255.255.255"):
    """Find devices. Returns one dict per device, with source_ip added."""
    sock.sendto(build_frame(WILDCARD_UID, read_pdu(REG_IDENTITY, IDENTITY_COUNT)), (destination, CONFIG_PORT))
    devices = []
    for source_ip, reply in collect(sock, wait_s):
        identity = decode_identity(response_registers(reply["response"]))
        if identity is not None:
            devices.append({"source_ip": source_ip, **identity})
    return devices


def read_network(sock, uid, wait_s=0.8, destination="255.255.255.255"):
    """Read one device's network block, addressed by UID. Returns a dict, or None if no reply."""
    sock.sendto(build_frame(uid, read_pdu(REG_NETWORK, NETWORK_COUNT)), (destination, CONFIG_PORT))
    for _, reply in collect(sock, wait_s):
        if reply["uid"] == uid:
            r = response_registers(reply["response"])
            return {
                "version": r[0], "flags": r[1], "dhcp": bool(r[2]),
                "ip": regs_to_ip(r[3], r[4]), "mask": regs_to_ip(r[5], r[6]),
                "gateway": regs_to_ip(r[7], r[8]),
                "dns1": regs_to_ip(r[9], r[10]), "dns2": regs_to_ip(r[11], r[12]),
            }
    return None


# ---- UDP config protocol: frames that CHANGE a device (not sent by this module) ----

def set_network_frames(uid, ip, mask, gateway, dns1, dns2):
    """The two frames the vendor tool sends to store a static IP. Restart afterwards to apply."""
    regs = [1, 3, 0] + ip_to_regs(ip) + ip_to_regs(mask) + ip_to_regs(gateway) \
        + ip_to_regs(dns1) + ip_to_regs(dns2) + [0] * 14
    return [build_frame(uid, write_pdu(REG_NETWORK, regs)), command_frame(uid, CMD_COMMIT)]


def command_frame(uid, command):
    return build_frame(uid, write_pdu(REG_COMMAND, [command]))


# ---- Modbus TCP: digital IO ---------------------------------------------------

def _recv_exact(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError("module closed the connection")
        data += chunk
    return data


def _modbus(ip, pdu, unit=1, timeout=1.0):
    request = struct.pack(">HHHB", 1, 0, len(pdu) + 1, unit) + pdu
    with socket.create_connection((ip, MODBUS_PORT), timeout=timeout) as sock:
        sock.sendall(request)
        header = _recv_exact(sock, 7)
        return _recv_exact(sock, struct.unpack(">H", header[4:6])[0] - 1)


def _read_bits(ip, function, count):
    reply = _modbus(ip, struct.pack(">BHH", function, 0, count))
    if reply[0] & 0x80:
        raise ValueError(f"{ip} exception {reply.hex(' ')}")
    return [bool(reply[2 + i // 8] >> (i % 8) & 1) for i in range(count)]


def read_identity(ip):
    """FC03 of the identity block over Modbus TCP: model and channel counts without UDP."""
    reply = _modbus(ip, struct.pack(">BHH", 3, REG_IDENTITY, IDENTITY_COUNT))
    if reply[0] & 0x80:
        raise ValueError(f"{ip} exception {reply.hex(' ')}")
    return decode_identity([v[0] for v in struct.iter_unpack(">H", reply[2:2 + reply[1]])])


def read_inputs(ip, count):
    """FC02. Index 0 is DI00. Take count from the identity: reads past the real range don't fail."""
    return _read_bits(ip, 2, count)


def read_outputs(ip, count):
    """FC01. Index 0 is DO0. Take count from the identity; a TP5321 has none."""
    return _read_bits(ip, 1, count)


def write_output(ip, channel, on):
    """FC05. CHANGES A PHYSICAL OUTPUT, and it stays changed after the program exits."""
    pdu = struct.pack(">BHH", 5, channel, 0xFF00 if on else 0x0000)
    if _modbus(ip, pdu) != pdu:
        raise OSError(f"{ip} refused DO{channel}")
```

To change an IP once approved, send each frame from `set_network_frames` in order with `sock.sendto(frame, ("255.255.255.255", ckdz.CONFIG_PORT))`, check each reply with `ckdz.collect`, then have the module rebooted (section 7.6).

## 9. Pitfalls

| Pitfall | What goes wrong | What to do |
|---|---|---|
| Listening only on the sending port | No replies ever arrive | Listen on 52445 (section 6.1) |
| Normal IP byte order | The module gets a reversed address | Use `ip_to_regs` (section 7.4) |
| Reading back straight after an IP write | The old values appear, which looks like a failure | Check after the reboot (section 7.6) |
| Using a Modbus CRC | Module likely ignores the frame | Use the vendor checksum (section 6.3) |
| Treating the checksum as reliable | Different commands can share a value | Compare the actual bytes |
| Vendor tool left open | Binding port 52445 fails with `WinError 10048` | Ask for it to be closed. Don't take over the port with `SO_REUSEADDR` while it's in use |
| Several network adapters | A broadcast leaves on the wrong one, such as Wi-Fi | Bind to the adapter's IP on Windows |
| Linux socket bound to one IP | Linux generally doesn't deliver broadcasts to it, so replies go missing. Untested here | Bind to `""` and send to the subnet broadcast, such as `192.168.2.255` |
| Probing to count channels | Reads beyond the real range still succeed and return zeros | Read identity register 21 (section 7.2) |
| Assuming a channel count | A TP5163 has DO0 to DO11 only, and a TP5321 has 32 inputs and no outputs | Take counts from register 21 for every module |
| Trusting a recorded IP | Module addresses in this installation have changed without record | Search or read identity before acting |
| `MSG_WAITALL` with a socket timeout | Windows raises `WinError 10045` | Loop on `recv` |
| Shifting a byte in PowerShell | `$byte -shl 8` loses the value | Cast to `[int]` first |

## 10. Open questions

| Question | Why it matters | How to settle it |
|---|---|---|
| Does the restart command `0x5AA2` work? | It would avoid a manual power cycle | Approved test on a spare module |
| Can an IP be written from a different subnet? | It would allow recovering a module with an unknown address. Reads already work this way | Approved test on a spare module |
| What do the two bits of `0xA100` reg 1 mean? | The tool writes 3, but it reads 1 afterwards | Unknown. Writing 3 had no visible effect |
| Does a TP5162 behave the same? | None has been seen. The tool has no model-specific code, so it should | Repeat section 4 on a TP5162; register 21 should read `1010` |
| What do capability bits `0x10` and `0x20` mean? | The tool's "CAN" reading looks wrong | Compare across more models |
| Does a daisy chain keep working when a module in it is unpowered? | One dead module could cut off all those behind it | Power one module down and ping the next |
| Do `0x20` and `0x22` hold the DO and DI words? | Could read all IO in a single request | Read them with a channel active |
| Can config registers be written over Modbus TCP? | It would be a second route to change settings | Don't test without approval |
| What do the unnamed identity fields mean? | Probably firmware or build data | Compare across modules and firmware versions |
| How many Modbus TCP clients can connect at once? | Could affect multi-program use | Open several connections and observe |

## 11. Where this came from

The UDP protocol was reconstructed by static disassembly of `ckConfTool2022 V3.51.exe`, the vendor's Windows configuration tool (Qt5, 32-bit, MinGW, built 2024-11-18). No source code was available. Live results came from tests on 2026-11-05 (read-only checks, plus human-approved IP changes on two modules, there and back), the owner's output and button checks from 2026-11-06, and on 2026-11-17 a read-only Modbus TCP survey of the module list and a read-only UDP search, which found the `.51` module on `.12`. The exe contains neither model name, and it treats all models the same way based on what they report. It also has no code for reading or switching IO.

Useful addresses for anyone continuing the disassembly (image base `0x400000`):

| Address | Function |
|---|---|
| `0x412680` | Checksum |
| `0x40C0E0` | Socket binding loop |
| `0x40D460` | Send |
| `0x40E7B0` | Read slot |
| `0x40D6D0` | Reply decoder |
| `0x40EF8A` to `0x40FFCE` | Reply validation |
| `0x4111C0`, `0x411D10` | Read and write frame builders |
| `0x418F00` | Search frame builder |
| `0x418C40`, `0x418980` | Commit, restart |
| `0x419BBC` | Register block table |
| `0x41C7D0` | Ethernet block encoder |
| `0x424810`, `0x427B70` | IP string conversion |
| `0x428710` | "Write Ethernet config" button |
| `0x42C240` | Search result handler |

Related files in this folder, neither needed to use this document:

- `_obsolete-code/do_on.py`: a small example that holds DO0 and DO6 on until stopped, on both modules. The owner confirmed that it works. It switches real outputs, so rule 2 applies.
- `docs/hardware.json`: the intended list of modules: IP, MAC, model, and which machines' buttons and LEDs each serves.
- `gvievo-01/`: an AGV project that uses a module for IO over Modbus TCP, in `agv_core/drivers/dio.py`. Its notes are the source of the [DOC] items. Its code expects 16 outputs, and its documents disagree on which module model it uses.
