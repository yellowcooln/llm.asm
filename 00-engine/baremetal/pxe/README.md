# Diskless RTX 3060 boot with iPXE

Experimental **x86-64 UEFI** profile for the **GA104 GeForce RTX 3060 12 GB, `10de:2487`**. This is not the GA106 model or the 3060 Ti. The profile has its own one-entry PCI table: it will not initialize a different card on a mixed system. This does not implement multi-GPU inference.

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
