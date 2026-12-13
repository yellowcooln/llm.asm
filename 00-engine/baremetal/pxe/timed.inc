; Single-shot GA104 M1 diagnostic. Entered only by the separate timed EFI.
; Clock calibration runs before the final EFI memory map. Everything from
; D16 through the reset request runs without boot services, video or UART.
%define TIMED_STALL_US 100000

timed_read_tsc:
    lfence
    rdtsc
    shl rdx,32
    or rax,rdx
    ret

; Take the shortest of three 100 ms firmware stalls; require two consistent
; samples. A missing or implausible clock must not produce a false timing code.
timed_calibrate:
    push rbx
    push r12
    push r13
    push r14
    mov r12,-1
    mov r13,-1
    mov r14d,3
.sample:
    call timed_read_tsc
    mov rbx,rax
    mov edi,TIMED_STALL_US
    boot_call 248                       ; EFI_BOOT_SERVICES.Stall
    test rax,rax
    jnz .done
    call timed_read_tsc
    sub rax,rbx
    cmp rax,10000000                    ; 100 MHz lower bound
    jb .done
    cmp rax,1000000000                  ; 10 GHz upper bound
    ja .done
    cmp rax,r12
    jae .second
    xchg rax,r12
.second:
    cmp rax,r13
    cmovb r13,rax
    dec r14d
    jnz .sample
    sub r13,r12
    imul r13,r13,50                     ; at most 2% apart
    cmp r13,r12
    ja .done
    imul rax,r12,10
    mov [timed_hz],rax
    imul rax,rax,10
    mov [timed_budget],rax              ; 10 s from D16 for GSP_INIT_DONE
.done:
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

%ifdef PXE_TIMED
timed_arm:
    cmp byte [timed_armed],0            ; a repeated HS event cannot restart time
    jne .done
%ifdef PXE_M2_TIMED
    pxe_step 16, "START TIMER NOW | 30s PASS / 50s GSP / 70s setup / 90s bind / 110s data"
%else
    pxe_step 16, "START TIMER NOW | 20s OK / 40s GSP error / 60s timeout"
%endif
    sfence                              ; finish WC framebuffer writes
    mov byte [draw_enabled],0
    mov byte [diag_serial_dead],1
    call timed_read_tsc
    mov [timed_start],rax
    mov byte [timed_armed],1
.done:
    ret

timed_deadline:
    call timed_read_tsc
    sub rax,[timed_start]
    cmp rax,[timed_budget]
    jae timed_timeout
    ret

timed_result:
    cmp byte [timed_armed],1
    je .armed
    say timed_unarmed
    jmp halt
.armed:
    call timed_deadline
    ; queue_pop checked wire length. Refuse to report a malformed header as OK.
    cmp dword [gsp_rx_wire+16+R610_RPC.version],RPC_VERSION
    jne halt
    cmp dword [gsp_rx_wire+16+R610_RPC.signature],RPC_SIGNATURE
    jne halt
%ifdef PXE_M2_TIMED
    ; A valid M1 success only authorizes the real M2 call, never a pass code.
    cmp dword [gsp_rx_wire+16+R610_RPC.result],0
    jne timed_timeout
    mov eax,1
    jmp ga102_run_fwsec_frts.done_ret

; CF=1 while the M2 wait budget remains (25s total, including GSP init).
; Keep the first reset slot distinct from slower failures. Clobbers RAX/RDX.
timed_m2_budget:
    call timed_read_tsc
    sub rax,[timed_start]
    imul rdx,[timed_hz],25
    cmp rax,rdx
    ret

timed_timeout:
    mov ecx,50                         ; GSP timeout or nonzero init result
%else
    mov ecx,20
    cmp dword [gsp_rx_wire+16+R610_RPC.result],0
    je timed_finish
    mov ecx,40
    jmp timed_finish

timed_timeout:
    mov ecx,60
%endif

timed_finish:
    cmp byte [timed_armed],1
    jne halt
    mov byte [timed_armed],0
    imul rcx,[timed_hz]
.wait:
    pause
    call timed_read_tsc
    sub rax,[timed_start]
    cmp rax,rcx
    jb .wait
    sub rax,rcx
    mov rdx,[timed_hz]
    add rdx,rdx
    cmp rax,rdx                         ; don't report a substantially late code
    ja halt
    mov al,[timed_cf9]
    test al,al
    jz .keyboard
    mov dx,0xcf9
    out dx,al                           ; only the FADT-approved reset byte
    jmp halt
.keyboard:
    ; Bounded variant of the normal console's i8042 reboot. No retries.
    mov ecx,65536
.ready:
    in al,0x64
    test al,2
    jz .pulse
    pause
    loop .ready
    jmp halt
.pulse:
    mov al,0xfe
    out 0x64,al
    jmp halt

timed_bad_clock: db `Unreliable clock; NOT ARMED. No reset.\r\n`,0
timed_rate: db `TSC Hz (hex)=`,0
timed_unarmed: db `GSP_INIT_DONE before D16; NOT ARMED. No reset.\r\n`,0
%endif
