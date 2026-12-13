# Diskless RTX 3060 boot with iPXE

Experimental **x86-64 UEFI** profile for the **GA104 GeForce RTX 3060 12 GB, `10de:2487`**. This is not the GA106 model or the 3060 Ti. The profile has its own one-entry PCI table: it will not initialize a different card on a mixed system. This does not implement multi-GPU inference.

## GPU inference, USB controls and benchmark

Use `make pxe-3060-qwen NVIDIA=/path/to/r610 FIRMWARE=/path/to/gsp_ga10x.bin GGUF=/path/to/qwen35.gguf` from `00-engine/baremetal`. The default output is `build/rtx3060-qwen.img`. This is a separate SM86 payload (`qwen35/build/pxe-run/`); do not mix it with the interactive engine. Use the trusted Qwen3.5-9B Q5_K_M GGUF, not a split file. A SHA check verifies transfer, not model trust. Use this single entry in place of the older profiles:

```sh
python3 pxe/menu.py menu.before --qwen-only --image http://192.0.2.10:8081/rtx3060-qwen.img --mac 52:54:00:01:23:45 > menu.candidate
```

Change **both** the HTTP location and its alias in `nginx.conf.example` to match the new image. Keep the target-only ACL and the existing default boot. The renderer replaces only the two marked blocks; do not combine `--qwen-only` with any diagnostic URL. The older build targets remain available for recovery, not as required live entries.

After model verification, M1 and the M2 compute/readback check, **D20** starts the Qwen engine. A guarded BAR1 framebuffer recovery (adapted from upstream `2949357e5a56a8aad938949e3c0ae8f8b64d9290`, tested upstream on another GPU) addresses the single-display GSP handoff. No display recovery is attempted for an unrelated GOP owner or an out-of-range aperture. COM1 remains a second output. A still picture does not prove an engine hang.

- **D21**: graph initialized; **D22**: prefilling the raw completion prefix `The capital of France is` with a 2,048-token context.
- **D23**: greedy head and up to 15 subsequent decode steps. Output is a single-line ASCII preview (other bytes replaced by spaces), followed by the actual generated token IDs and count. The prompt is not model output.
- **D24**: a nonempty completion reached EOS or 16 tokens. Check the text and IDs for plausibility; the marker alone does not validate model quality, performance or numerical parity. A missing GPU, invalid ID, empty result, failed engine or inconsistent context position cannot produce D24.

The profile bypasses the OS shell and networking after the loader. **Wait for `USB keyboard ready` after D24.** Use the PiKVM keyboard or a boot-protocol USB keyboard directly on the X370 chipset controller. Tap keys separately (release between presses). `R` then `Y` requests a restart. `S` then `Y` requests ACPI S5 if offered. Esc or another non-Y command cancels. No timer or automatic restart. No OS shutdown runs because Debian is not running. No disk writes or firmware-variable changes are needed. These controls are also available on ordinary diagnostic stops but not early boot failures, CPU faults or hard hangs.

Use only on a dedicated test host: controller initialization resets devices on that xHCI controller. Only the first eligible controller (AMD `1022:43b9` or qemu-xhci) and directly attached boot keyboards are supported. The controller enables switchable root-port power and allows a bounded settle window when no device is present. After a reset, require the reset-change flag, connection, enable and nonzero speed together and recheck after recovery. Retry once only if still connected and disabled, not over-current or stuck resetting. The `PORTSC` snapshots are the original and final readings for the reported port; `resets` counts requests. A zero `last CC` before slot setup is not an error from the keyboard. `COM1 only` means the printed controls require a wired serial console. `USB stage` and the last port/transfer code remain on screen if discovery fails; the code is the last observed completion, not necessarily the cause. No hotplug, hubs or chat shell. COM1 (115200 8N1) is an alternative if physically connected. A PiKVM composite device uses the HID keyboard interface, not its mouse or storage interfaces.

### B: controlled benchmark

After a successful smoke decode, `B` (automatic once if no USB keyboard is found) runs one unreported warm-up and three measurements. Read the results before exiting. Each starts with cleared state and the same 128-token raw count prefix (see `pxe/bench.inc`), FP16 KV, 2048 context. Require the same prompt ID checksum (`F965DC59` on Qwen3.5-9B Q5_K_M). No tokenization, loading, printing or network time in the timed region. The clock is calibrated against UEFI Stall; an inconsistent clock disables `B` without disabling power commands.

- First token: prefill through first greedy head, in microseconds. PP128 = 128 divided by this interval in seconds, **including the first head**.
- TG63: the following 63 greedy steps per second; 64 new tokens total. Initial EOS or a truncated sample is not reported as a completed trial. IDs are a compact 32-bit comparison aid, not a cryptographic guarantee: start at 2166136261, XOR each whole token ID then multiply by 16777619 modulo 2^32.
- Compare like-for-like warmed samples, not transfer time. A CUDA implementation on Linux is a separate runtime, not a measure of OS overhead in isolation.

For isolated QMP controls testing build `qwen-limit` and `qwen-invalid` with `pxe/probe.py` after building the payload. Run `python3 pxe/controls_test.py CASE FIXTURE.efi NEW_DIR --code OVMF_CODE.fd --vars OVMF_VARS.fd` using `bench`, `off`, `reset` or `absent` with the limit fixture, `error` with the invalid fixture and `short` with `qwen-short-bench` to check early EOS during the second measured run. Trial zero is warm-up. `First IDs` is the first eight generated token IDs of trial one. These boots use artificial callbacks and synthetic IDs; **never use their rates as GPU measurements or publish their media**.

## What boots

`make pxe-3060` creates a network disk, **not** a Linux initrd or a CD ISO. [iPXE HTTP SAN](https://ipxe.org/sanuri#http) exposes the image as a 512-byte-sector disk. It reads `EFI/BOOT/BOOTX64.EFI` and `GSP.DAT` from a 104 MiB FAT32 filesystem. The single GGUF follows that filesystem, padded to a sector at the end. No FAT file over 4 GiB or legacy `MODEL.DAT` is needed.

The EFI program uses the loaded image's own device handle for Block I/O, checks the last LBA, and reads the GGUF into contiguous UEFI-allocated RAM. It does not scan the local disks for model data. The model offset, length, and SHA-256 are compiled into the EFI application. Only an exact digest match permits the normal firmware exit and GPU path. The standard ISO path uses a different layout and still works independently of this profile.

Use a trusted, isolated boot network and an access-controlled static origin. This is **not authenticated boot**: hashes inside the same image do not protect against malicious replacement. Plain HTTP does not encrypt the weights. Do not publish images, firmware, keys, local addresses or live boot menus in the fork. The boot server must support HEAD and byte ranges beyond 4 GiB. Neither a mounted network share nor an SMB password is needed by the EFI application.

## Build on Linux x86-64

Use a fresh checkout, Python 3.10+, GNU make/binutils, NASM (tested with 2.16.01), dosfstools, mtools and awk. Obtain NVIDIA's **610.43.02** [open kernel module sources](https://github.com/NVIDIA/open-gpu-kernel-modules/tree/57130a2702d565be81200ea2e114abcb0455e8bb) and the matching `gsp_ga10x.bin` from NVIDIA's firmware package. No host driver replacement is needed. The firmware pin is the same as upstream's `tests/fixtures.py`. The existing GA10x boot blob extractor reads the two GA102 generated C arrays under `src/nvidia/generated/`. Check any redistribution terms separately.

```sh
# From repository root; change all input paths to real local files.
model=/path/to/Qwen3.5-9B-Q5_K_M.gguf
make -C 00-engine/kernels/sm86/qwen35-moe build/qwen35
00-engine/kernels/sm86/qwen35-moe/build/qwen35 -m "$model" --inspect
python3 -m unittest discover -s 00-engine/baremetal/pxe -v
make -C 00-engine/baremetal pxe-3060 \
  NVIDIA=/path/to/open-gpu-kernel-modules-610.43.02 \
  FIRMWARE=/path/to/gsp_ga10x.bin \
  GGUF="$model" PXE_OUT=build/rtx3060.img
sha256sum 00-engine/baremetal/build/rtx3060.img
```

Use a new output path for each build. A valid GGUF header, a successful `--inspect`, and a file smaller than VRAM are **not** proof of inference compatibility. Use a single supported Qwen3.5 GGUF with headroom for KV cache, scratch buffers and firmware. No separate PLE files. Allow at least 1.5× the model size in system RAM plus UEFI allocation headroom. The FAT metadata can vary across builds; verify the whole image after transferring it, not by comparing independently formatted FAT images.

GA104 uses the same MAIN context accounting already implemented for Ada (see [upstream #197](https://github.com/alesha-pro/llm.asm/pull/197)). The frame-buffer region selector also preserves its descriptor across diagnostic output ([upstream #251](https://github.com/alesha-pro/llm.asm/issues/251)). Physical GA104 validation is still required.

## Diagnostic image (optional)

Use `make -C 00-engine/baremetal pxe-3060-diag` with the same NVIDIA, FIRMWARE and GGUF inputs and a **different** `PXE_OUT` (default `build/rtx3060-diag.img`). The normal target does not enable tracing. Keep both images. Add a second exact-match `location = /rtx3060-diag.img` with the same client restriction and its own alias, then pass `--diagnostic http://192.0.2.10:8081/rtx3060-diag.img` alongside `--image` when rendering the menu. Removing `--diagnostic` and rendering again restores the single entry. No boot default changes.

Choose **llm.asm - RTX 3060 (DIAGNOSTIC)**. Capture the last screen including the last `[Dnn]` and the lines below it. These markers identify code reached, not proof of a successful operation:

- D01–D05: console, target PCI match, FWSEC and BooterLoad; D06: status queue linked.
- D07–D14: event 0x1027 suspend, Falcon reset, IMEM, DMEM, HS launch, RISC-V resume and SEC2 reload. D15: reload handler epilogue. D16: back in the caller, before the next poll. These events can recur.
- D17: `GSP_INIT_DONE` received, D18: result zero, D19: M2 entry, D20: M2 passed and about to call the engine. D20 does not prove generation.
- `WAIT` shows hex read/write indexes in the status (SQ) and command (CQ) rings, M1 poll/event counts and last RPC function. Snapshots are not atomic. Heartbeats are spaced by 5 billion TSC ticks, with a 30 billion tick M1 event budget including busy polls. A timeout or HS failure stops this diagnostic boot with the last step instead of continuing into the shell. Timing can differ from the normal image.
- A fatal CPU exception after console startup reports the vector, error, RIP, image-relative offset (RVA), CR2 and last stage. CR2 is meaningful for page faults. In this flat EFI layout the RVA is also the file offset for instructions inside the image. Keep the corresponding EFI for comparison. COM1 is attempted first, with bounded waits. If the framebuffer stops updating or the CPU stalls inside an MMIO access, no software message is guaranteed; use serial capture when available.

### Isolated display regression probes

After building the image, run from `00-engine/baremetal` on a KVM host with NASM, QEMU and a matching OVMF pair. `CODE` and `VARS` are paths to the firmware and variable template. Use a new test directory. These temporary test executables skip payload I/O, **not** the actual IDT/console setup. One executes UD2, the other initializes empty host queues and enters the M1 poll loop without a GPU. The test VM has no NIC or physical disks. Never install either probe in a boot menu.

```sh
scratch=$(mktemp -d)
for case in fault timeout; do
  python3 pxe/probe.py "$case" "$scratch/$case.efi" &&
  python3 pxe/probe.py "$case" "$scratch/$case.efi" --run "$CODE" "$VARS" "$scratch/$case" || exit 1
done
```

Inspect `frame.ppm` and `serial.txt` in each result directory. Expect CPU fault vector 6 at the UD2 offset and an empty queue with advancing polls followed by D06 timeout, respectively. Neither is a hardware inference test.

## One-shot timed reset (optional, diagnostic only)

For a machine whose display stops updating near D16 and has no accessible serial port, build `pxe-3060-timed` with the same input files and a **third** new `PXE_OUT` (default `build/rtx3060-timed.img`). Serve that image at its own restricted exact location. Add `--timed http://192.0.2.10:8081/rtx3060-timed.img` to the menu renderer alongside the other two URLs. Omit `--timed` to remove the entry. Never make this a default or unattended boot target.

**Selecting `llm.asm - RTX 3060 (TIMED RESET)` intentionally requests one automatic system reset.** It is not a model session. Use a one-time UEFI boot and time from **`[D16] START TIMER NOW`** to the first reset sign (video loss or POST, not the OS login). A still picture after D16 is intentional. Do not select it again when the machine comes back.

| Approximate elapsed time | Outcome of this probe only |
| --- | --- |
| 20 s | Received `GSP_INIT_DONE`, result zero. No M2 or inference test. |
| 40 s | Received `GSP_INIT_DONE`, nonzero result. |
| 60 s | No `GSP_INIT_DONE` by the 10 s deadline after D16. |
| Missing marker, ambiguous timing or no restart by 75 s | Inconclusive. A stopped CPU, another error, lost video or an unsupported reset path can all prevent a readable result. |

The EFI calibrates the timestamp counter using three firmware stalls before exit. It refuses to arm with an unreliable calibration. The first successful HS return anchors all timings; subsequent returns do not re-arm. After the marker, normal display and UART output are suppressed, not just hidden in the menu. This build does not attempt inference. The one reset write uses a recognized ACPI I/O reset register or the bounded legacy keyboard-controller path. It does not change boot order, write disks or install a persistent watchdog. Unexpected resets or time offsets from video recovery can be ambiguous.

For isolated KVM tests use the same `probe.py` commands above with `reset-ok`, `reset-error`, and `reset-timeout`. These **VM-only** EFI fixtures enter the real post-HS path with synthetic R610 completions or empty rings, not an emulated NVIDIA GPU. QMP must report `guest-reset` within two seconds of the target time, and the two captured frames must match. Never deploy a fixture. Test real network media separately; the no-GPU path should stop short of D16 and must not initiate a timed reset.

## M2 compute and VRAM timed reset (optional)

Build `pxe-3060-m2` with the same inputs, using another new `PXE_OUT` (default `build/rtx3060-m2.img`). Give it its own restricted exact-match origin location. Add `--m2-timed http://192.0.2.10:8081/rtx3060-m2.img` alongside the existing image URLs. Remove only that argument and re-render to revert. Leave the normal OS first and do not chain either timed probe automatically.

**Tools → llm.asm - RTX 3060 (M2 TIMED RESET)** is a separate, one-shot reboot test, not the shorter M1 `TIMED RESET` test. Use a stopwatch or record video. Time the first restart indication from **`[D16] START TIMER NOW`**, not from selecting the entry or the end of the download. The display deliberately stops updating there. Do not reselect the test during the reboot.

| Seconds after D16 | Interpretation |
| --- | --- |
| 30 | GSP initialization returned zero, the smoke kernel completed and all 256 words copied from VRAM matched. |
| 50 | GSP initialization returned nonzero or missed the 10-second post-D16 deadline. M2 did not start. |
| 70 | M2 steps 1–19: resource setup, mapping, scheduling or initial semaphore failed. |
| 90 | M2 steps 20–21: compute/copy channel initialization failed. |
| 110 | M2 steps 22–24: kernel completion, DMA copy or word comparison failed. |
| No marker, ambiguous timing or no reset by 125 seconds | Inconclusive. A blocked MMIO access, exception, late result or unavailable reset path can prevent a code. |

Only a valid zero-result `GSP_INIT_DONE` permits entry to the normal GA10x M2 implementation. This profile omits the sustained performance boost, bounds polling, requires exact completion semaphore values and treats a TLB invalidate timeout as failure. The success path requires the real 256-thread SM86 dispatch, a 1 KiB VRAM-to-host copy and every `out[i] == 3*i + 0x1000` check. The pass must arrive within 25 seconds of D16. The test does not start Qwen, benchmark throughput or verify all VRAM. No disk writes, boot-order changes or persistent reset flag are required.

Offline `pxe/probe.py` cases: `m2-ok`, `m2-gsp`, `m2-timeout`, `m2-setup`, `m2-bind`, `m2-compute`, `m2-copy`, `m2-mismatch`. These intentionally bypass hardware in **test-only** temporary sources. They exercise the return path, reset codes and host-side checks with synthetic inputs, including a stale completion value and corruption of only the last readback word. They do not demonstrate physical GPU success. Do not deploy a fixture.

## Serve and select

1. Put the finished `.img` outside any public document root, readable only by the origin service. Adapt `nginx.conf.example` to your volume, listener and **reserved client IP**. The provided example uses documentation-only addresses. On ifupdown systems with a separate data volume see `nginx-order.conf.example`. Validate `nginx -t` before activation. Confirm HEAD returns the exact file length and a request for the last sector returns 206 with the right Content-Range. Verify access from other hosts is denied.
2. Use a UEFI iPXE build with HTTP SAN support. For a one-off test from the iPXE shell after DHCP:

   ```ipxe
   sanboot --no-describe --drive 0x81 http://192.0.2.10:8081/rtx3060.img
   ```

   For a compatible netboot.xyz menu, render a private copy. The script expects the existing `Tools`, `windows`, `main_menu`, `error` and dispatch structure. It does not provision DHCP, generate a new loader or change the default. MAC gating controls menu visibility, not access to the HTTP server.

   ```sh
   python3 00-engine/baremetal/pxe/menu.py menu.before \
     --image http://192.0.2.10:8081/rtx3060.img \
     --mac 52:54:00:01:23:45 > menu.candidate
   diff -u menu.before menu.candidate
   ```

   Back up the live menu, check for drift and publish atomically. Verify both HTTP and TFTP copies. Use the one-time **UEFI IPv4** boot choice, not legacy BIOS network boot. Leave the OS first in the permanent boot order. The local development EFI application is unsigned and requires firmware that permits it.
3. Select `llm.asm - RTX 3060 (UEFI, experimental)` under Tools. Expect firmware loading, model progress, `PXE GGUF SHA-256 OK` on serial and `ExitBootServices OK`. A disposable UEFI VM without the target GPU should reach `GPU: no matching PCI device found`. This tests the transport and loader only. On the physical system check `GSP_INIT_DONE`, `M2 PASS`, engine ready, and an actual prompt/response. Use a monitor and PS/2 keyboard or COM1 serial (115200 8N1); USB keyboard emulation after firmware exit is platform-dependent.

Firmware networking **ends** at exit. The project needs a separate native NIC driver for its runtime web API; successful PXE does not mean that API will work. For rollback, select the original local OS at next boot, restore the backed-up menu if it has not otherwise changed, and remove only this image's HTTP site. Do not overwrite an installed disk with this file.
