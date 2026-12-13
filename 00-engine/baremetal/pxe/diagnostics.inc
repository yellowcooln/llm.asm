; Opt-in GA104 network boot tracing. Code and strings are read-only. State is
; in state.inc. No firmware calls, allocation, NIC or GPU MMIO in these helpers.
; Fatal faults only: RBP points to the normalized exception frame. The original
; UART report ran with drawing disabled; the caller guards against recursion.
diag_fault:
    mov byte [font_scale],1
    mov byte [tui_active],0
    mov dword [scroll_top],0
    mov dword [cursor_x],0
    mov dword [cursor_y],0
    mov dword [foreground],0x00ffffff
    mov dword [background],0x00303030
    ; Clear a short band so a shorter report cannot leave old register digits
    ; attached. Use 2x glyphs on wide KVM displays, keep the trace below.
    cmp dword [height],128
    jb .paint
    mov ecx,[stride]
    imul rcx,rcx,120
    mov rdi,[fb]
    mov eax,[background]
    rep stosd
    cmp dword [width],1152
    jb .paint
    mov byte [font_scale],2
    mov dword [cursor_x],16
    mov dword [cursor_y],8
.paint:
    mov byte [draw_enabled],1
    say d_fault
    field k_vector,[rbp]
    field k_error,[rbp+8]
    call nl
    field k_rip,[rbp+16]
    say d_rva
    lea rdx,[image]
    mov rax,[rbp+16]
    sub rax,rdx
    call hex
    say k_cr2
    mov rax,cr2
    call hex
    call nl
    field d_rsp,[rbp+40]
    field k_flags,[rbp+32]
    call nl
    mov rdi,[diag_stage]
    test rdi,rdi
    jz halt
    say d_last
    mov rdi,[diag_stage]
    call puts
    jmp halt

; Snapshot host RAM only. The read pointer for a ring lives in its peer's
; swapped RX header. Validate offset before indexing, even during reset.
; RDI = TX header, RSI = peer header. Print low 32 bits in hex.
diag_ring:
    mov eax,[rdi+16]
    call diag_hex32
    say d_read
    mov eax,[rsi+24]
    test al,3
    jnz .invalid
    cmp eax,32
    jb .invalid
    cmp eax,4096-4-32
    ja .invalid
    mov eax,[rsi+rax]
    jmp diag_hex32
.invalid:
    say d_invalid
    ret

diag_hex32:
    push rbx
    push rcx
    mov ebx,eax
    mov ecx,8
.loop:
    rol ebx,4
    mov eax,ebx
    and eax,15
    add al,'0'
    cmp al,'9'
    jbe .out
    add al,7
.out:
    call emit
    loop .loop
    pop rcx
    pop rbx
    ret

diag_queue:
    pushfq
    push rax
    push rdi
    push rsi
    lfence
    say d_sq
    lea rdi,[gsp_mq_buf+0x41000]
    lea rsi,[gsp_mq_buf+0x1000]
    call diag_ring
    say d_cq
    lea rdi,[gsp_mq_buf+0x1000]
    lea rsi,[gsp_mq_buf+0x41000]
    call diag_ring
    call nl
    say d_polls
    mov eax,[diag_polls]
    call diag_hex32
    say d_events
    mov eax,[diag_events]
    call diag_hex32
    say d_fn
    mov eax,[gsp_rx_wire+28]
    call diag_hex32
    call nl
    pop rsi
    pop rdi
    pop rax
    popfq
    ret

; Preserve the failing step. Do not perform additional MMIO after a timeout.
diag_stop:
    call nl
    say d_stop
    mov rdi,[diag_stage]
    test rdi,rdi
    jz halt
    call puts
    call diag_queue
%ifdef PXE_QWEN_RUN
    mov byte [pxe_can_bench],0
    jmp pxe_controls
%else
    jmp halt
%endif

d_fault: db `*** CPU FAULT | RTX 3060 DIAGNOSTIC | HALTED ***\r\n`,0
d_rva: db ' RVA=',0
d_rsp: db ' RSP=',0
d_last: db 'Last step: ',0
d_sq: db 'SQ wr=',0
d_cq: db '  CQ wr=',0
d_read: db ' rd=',0
d_invalid: db 'INVALID!',0
d_polls: db 'polls=',0
d_events: db ' events=',0
d_fn: db ' last fn=',0
d_stop: db 'DIAG STOP | last step: ',0
d_wait: db 'WAIT GSP_INIT_DONE | ',0
d_timeout: db `TIMEOUT waiting for GSP_INIT_DONE\r\n`,0
d_rpc_timeout: db `M2 RPC TIMEOUT\r\n`,0
d_bad_hs: db `Invalid GSP HS event\r\n`,0
d_hs_timeout: db `HS timeout or transfer failure\r\n`,0
