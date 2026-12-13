; Per-session GPU benchmark, only offered after the smoke completion.
; 1 warm-up + 3 samples. No token printing, file/network traffic or text
; decoding inside the measured intervals. Include first argmax in PP128.
pxe_bench:
    call clear_screen
    mov dword [cursor_x],16
    mov dword [cursor_y],16
    cmp byte [xhci_active],1
    je .header
    say ctl_none
    call ctl_diagnostic
.header:
    say bench_header
    mov rax,[timed_hz]
    call print_dec
    call nl
    lea rdi,[bench_prompt]
    mov esi,bench_prompt_len
    lea rdx,[bench_input]
    mov ecx,256
    call llm_hal_encode
    cmp rax,128
    jne .invalid
    say bench_in_msg
    lea rsi,[bench_input]
    mov ecx,128
    call bench_id_hash
    call nl
    say bench_warming
    xor r12d,r12d
.run:
    call llm_hal_reset
    call llm_hal_refresh_info
    cmp qword [llm_info_cur+LLM_INFO_CTX_POS],0
    jne .invalid
    lea r14,[bench_output]
    xor r13d,r13d
    call timed_read_tsc
    mov [bench_start_tsc],rax
    lea rdi,[bench_input]
    mov esi,128
    call llm_hal_prefill
    call llm_hal_greedy_head
    mov ebx,eax
    call timed_read_tsc
    mov [bench_first_tsc],rax
    sub rax,[bench_start_tsc]
    mov [bench_ttft_ticks],rax
.store:
    cmp rbx,[llm_info_cur+LLM_INFO_VOCAB]
    jae .invalid
    cmp ebx,[llm_info_cur+LLM_INFO_TOK_IM_END]
    je .invalid
    mov [r14+r13*4],ebx
    inc r13d
    cmp r13d,64
    je .finish
    mov edi,ebx
    call llm_hal_decode_step
    mov ebx,eax
    jmp .store
.finish:
    call timed_read_tsc
    sub rax,[bench_first_tsc]
    mov [bench_decode_ticks],rax
    call llm_hal_refresh_info
    cmp qword [llm_info_cur+LLM_INFO_CTX_POS],128+63
    jne .invalid
    cmp qword [bench_ttft_ticks],0
    jle .invalid
    cmp qword [bench_decode_ticks],0
    jle .invalid
    test r12d,r12d
    jz .next
    say bench_trial
    mov eax,r12d
    call print_dec
    say bench_first
    mov rax,[bench_ttft_ticks]
    mov ecx,1000000
    mul rcx
    div qword [timed_hz]
    call print_dec
    say bench_out_msg
    lea rsi,[bench_output]
    mov ecx,64
    call bench_id_hash
    call nl
    say bench_pp
    mov ecx,128
    mov rsi,[bench_ttft_ticks]
    call bench_rate
    say bench_tg
    mov ecx,63
    mov rsi,[bench_decode_ticks]
    call bench_rate
    say bench_units
.next:
    inc r12d
    cmp r12d,3
    jbe .run
    say bench_preview
    xor r13d,r13d
.preview:
    mov edi,[r14+r13*4]
    call llm_hal_decode_piece
    test rax,rax
    jz .invalid
    test rdx,rdx
    jz .invalid
    cmp rdx,4096
    ja .invalid
    mov rsi,rax
    mov rcx,rdx
.char:
    lodsb
    cmp al,32
    jb .space
    cmp al,126
    jbe .emit
.space:
    mov al,' '
.emit:
    call emit
    loop .char
    inc r13d
    cmp r13d,64
    jb .preview
    call nl
    say bench_done
    jmp ctl_menu
.invalid:
    say bench_failed
    jmp ctl_menu

; FNV-style checksum of token IDs (xor one u32 per multiply, not per byte).
bench_id_hash:
    mov eax,2166136261
.next:
    xor eax,[rsi]
    imul eax,eax,16777619
    add rsi,4
    loop .next
    jmp diag_hex32

; Two fixed decimal places. Positive deltas only, C <= 128, Hz <= 10 GHz.
bench_rate:
    imul rax,rcx,100
    mul qword [timed_hz]
    div rsi
    xor edx,edx
    mov ecx,100
    div rcx
    push rdx
    call print_dec
    mov al,'.'
    call emit
    pop rax
    xor edx,edx
    mov ecx,10
    div rcx
    add al,'0'
    call emit
    mov al,dl
    add al,'0'
    jmp emit

bench_header: db `Qwen3.5 | 128 in, 64 out | TSC Hz: `,0
bench_in_msg: db 'Prompt IDs: ',0
bench_warming: db `Warming up, then 3 measured runs...\r\n`,0
bench_trial: db 'Run ',0
bench_first: db '   First token: ',0
bench_out_msg: db ' us   IDs: ',0
bench_pp: db '  PP128: ',0
bench_tg: db '   TG63: ',0
bench_units: db ` tokens/s\r\n`,0
bench_preview: db 'Last output: ',0
bench_done: db `Benchmark complete | 3 runs, warm-up excluded\r\n`,0
bench_failed: db `Benchmark stopped: short/invalid result or clock.\r\n`,0
bench_prompt: db 'Count: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34'
bench_prompt_len equ $ - bench_prompt
