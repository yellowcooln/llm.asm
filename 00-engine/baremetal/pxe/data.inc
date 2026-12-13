align 2, db 0
pxe_welcome:    dw __utf16__(`llm.asm | RTX 3060 GA104 | Loading NVIDIA firmware...\r\n`),0
pxe_reading:    dw __utf16__(`Reading GGUF via iPXE (one dot per 512 MiB) `),0
pxe_dot:        dw '.',0
pxe_checking:   dw __utf16__(`\r\nChecking model SHA-256...\r\n`),0
pxe_success:    dw __utf16__(`Verified. Starting bare-metal engine...\r\n`),0
pxe_disk_error: dw __utf16__(`PXE disk mismatch. Use the complete HTTP SAN image.\r\n`),0
pxe_hash_error: dw __utf16__(`PXE GGUF checksum mismatch. Stopping.\r\n`),0
pxe_verified:   db `PXE GGUF SHA-256 OK\r\n`,0
