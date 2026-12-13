; Qwen PXE only. Dispatch local input only after completion or a controlled
; diagnostic stop. No HTTP/service startup, power timer or shell fallback.
pxe_controls:
    cmp byte [xhci_active],1
    je ctl_menu
    say ctl_find
    call xhci_kbd_init
    cmp byte [xhci_active],1
    jne .no_usb
    say ctl_ready
    jmp ctl_menu
.no_usb:
    say ctl_none
    call ctl_diagnostic
    cmp byte [pxe_can_bench],1
    jne ctl_menu
    cmp qword [timed_hz],0
    je ctl_menu
    jmp pxe_bench                      ; exactly once, no power action
ctl_menu:
    mov byte [pxe_pending],0
    cmp byte [xhci_active],1
    je .choose
    say ctl_serial
.choose:
    cmp byte [pxe_can_bench],1
    jne .options
    cmp qword [timed_hz],0
    je .unreliable
    say ctl_bench
    jmp .options
.unreliable:
    say ctl_clock
.options:
    say ctl_options
    cmp byte [have_s5],1
    jne .no_s5
    cmp word [pm1a],0
    je .no_s5
    say ctl_off
.no_s5:
    call nl
    sfence
.read:
    pause
    call xhci_kbd_poll
    test al,al
    jnz .key
    cmp byte [diag_serial_dead],0
    jne .read
    mov dx,0x3fd
    in al,dx
    cmp al,0xff
    je .read
    and al,0x1f
    cmp al,1
    jne .read
    mov dx,0x3f8
    in al,dx
.key:
    or al,32
    cmp byte [pxe_pending],0
    jne .confirm
    cmp al,'b'
    jne .power
    cmp byte [pxe_can_bench],1
    jne .read
    cmp qword [timed_hz],0
    je .read
    jmp pxe_bench
.power:
    cmp al,'r'
    je .ask_r
    cmp al,'s'
    jne .read
    cmp byte [have_s5],1
    jne .read
    cmp word [pm1a],0
    je .read
    mov byte [pxe_pending],'s'
    say ctl_ask_s
    jmp .read
.ask_r:
    mov byte [pxe_pending],'r'
    say ctl_ask_r
    jmp .read
.confirm:
    cmp al,'y'
    je .dispatch
    say ctl_cancel
    jmp ctl_menu
.dispatch:
    mov al,[pxe_pending]
    mov byte [pxe_pending],0
    cmp al,'r'
    je .reset
    cmp al,'s'
    jne ctl_menu
    call poweroff
    jmp .failed
.reset:
    say ctl_reset
    sfence
    mov al,[timed_cf9]
    test al,al
    jz .keyboard
    mov dx,0xcf9
    out dx,al
    jmp .settle
.keyboard:
    ; Use the same bounded keyboard-controller reset as M2. Never issue
    ; an arbitrary RESET_REG command from an unknown firmware table.
    mov ecx,65536
.wait:
    in al,0x64
    test al,2
    jz .pulse
    pause
    loop .wait
    jmp .failed
.pulse:
    mov al,0xfe
    out 0x64,al
.settle:
    mov ecx,1000
    call xk_mdelay
.failed:
    say ctl_fail
    jmp ctl_menu

ctl_diagnostic:
    say ctl_stage
    mov rdi,[xhci_phase]
    test rdi,rdi
    jz .end
    call puts
    say ctl_port
    mov eax,[xhci_port]
    call print_dec
    say ctl_cc
    mov eax,[xhci_cc]
    call print_dec
    cmp dword [xhci_port],0
    je .end
    call nl
    say ctl_regs
    mov eax,[xhci_pr_in]
    call diag_hex32
    say ctl_to
    mov eax,[xhci_pr_out]
    call diag_hex32
    say ctl_tries
    mov eax,[xhci_pr_tries]
    call print_dec
.end:
    call nl
    ret
ctl_stage: db 'USB stage: ',0
ctl_regs: db 'PORTSC: ',0
ctl_to: db ' -> ',0
ctl_tries: db '  resets: ',0
ctl_port: db '  port: ',0
ctl_cc: db '  last CC: ',0
ctl_find: db `USB: looking for a boot keyboard...\r\n`,0
ctl_ready: db `USB keyboard ready\r\n`,0
ctl_none: db `No USB keyboard. COM1 fallback (115200 8N1).\r\n`,0
ctl_serial: db 'COM1 only: ',0
ctl_bench: db '[B] Benchmark   ',0
ctl_clock: db `Unreliable clock: benchmark disabled.\r\n`,0
ctl_options: db '[R] Reboot',0
ctl_off: db '   [S] Shutdown',0
ctl_ask_s: db `Confirm shutdown: Y to power off, any other key cancels.\r\n`,0
ctl_ask_r: db `Confirm reboot: Y to restart, any other key cancels.\r\n`,0
ctl_cancel: db `Cancelled\r\n`,0
ctl_reset: db `Rebooting...\r\n`,0
ctl_fail: db `Power request did not complete.\r\n`,0
