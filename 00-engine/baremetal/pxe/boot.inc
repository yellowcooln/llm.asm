; iPXE HTTP SAN exposes a whole, read-only disk. Both the EFI file system
; and Block I/O must belong to LoadedImage.DeviceHandle. No disk scan.
; RSI: UTF-16 string for the firmware console, before ExitBootServices.
pxe_status:
    mov rdi,[system_table]
    mov rdi,[rdi+64]                     ; EFI_SYSTEM_TABLE.ConOut
    test rdi,rdi
    jz .done
    mov rax,[rdi+8]                      ; OutputString
    call efi_call
.done:
    ret

; Return the same r12/r13/r14 contract as the ISO block reader.
pxe_select_disk:
    mov rdi,[pxe_device]
    lea rsi,[block_io_guid]
    lea rdx,[protocol]
    boot_call 152                        ; HandleProtocol
    test rax,rax
    js .bad_disk
    mov r12,[protocol]
    mov r13,[r12+8]
    cmp byte [r13+5],1                   ; MediaPresent
    jne .bad_disk
    cmp byte [r13+6],0                   ; not a partition
    jne .bad_disk
    mov r14d,[r13+12]
    cmp r14d,512                         ; iPXE HTTP_BLKSIZE
    jne .bad_disk
    mov rax,[pxe_length]
    mov [q35_gguf_size],rax
    mov rdx,[pxe_offset]
    mov [q35_gguf_off],rdx
    add rax,rdx
    dec rax
    shr rax,9
    cmp [r13+24],rax                     ; exact last LBA, including final pad
    jne .bad_disk
    mov qword [q35_ple_size],0
    mov qword [q35_ple_off],0
    lea rsi,[pxe_reading]
    call pxe_status
    ret
.bad_disk:
    lea rsi,[pxe_disk_error]
    call pxe_status
    jmp fail

; Verify the precise GGUF bytes (not the last sector's padding). This
; guards against a stale or truncated image, not a hostile PXE server.
pxe_verify_model:
    lea rsi,[pxe_checking]
    call pxe_status
    call sha256_detect
    lea rdi,[sha256_ctx]
    call sha256_init
    lea rdi,[sha256_ctx]
    mov rsi,[q35_gguf_pa]
    mov rdx,[q35_gguf_size]
    shr rdx,6
    call sha256_blocks
    mov rcx,[q35_gguf_size]
    mov rsi,rcx
    and rsi,-64
    add rsi,[q35_gguf_pa]
    mov edx,ecx
    and edx,63
    lea rdi,[sha256_ctx]
    lea r8,[pxe_digest]
    call sha256_final
    lea rdi,[pxe_digest]
    lea rsi,[pxe_sha]
    mov ecx,32
    repe cmpsb
    jne .bad_hash
    say pxe_verified
    lea rsi,[pxe_success]
    call pxe_status
    ret
.bad_hash:
    lea rsi,[pxe_hash_error]
    call pxe_status
    jmp fail
