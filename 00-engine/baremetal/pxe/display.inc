; BAR1 display handoff adapted from alesha-pro/llm.asm 2949357e5a56a8aa.
; Only follow the exact GA104 PCI record owning GOP, with both BARs mapped.
; Never guess which adapter owns scanout or change bindings on a second GPU.
pxe_fb_snapshot:
    mov dword [pxe_fb_watch],0
    cmp dword [gpu_pci_id],0x248710de
    jne .out
    cmp r12,[gpu_pci_record]
    jne .out
    mov eax,[r12]
    cmp eax,[gop_owner]
    jne .out
    test r14,r14
    jz .out
    lea rdx,[pci_list]
    mov rcx,r12
    sub rcx,rdx
    lea rdx,[bar_lengths]
    cmp qword [rdx+rcx+8],0x00b80f54
    jb .out
    mov rax,[gpu_bar1]
    test rax,rax
    jz .out
    mov r8,[fb]
    sub r8,rax
    jc .out
    add r8,[fb_size]
    jc .out
    cmp r8,[rdx+rcx+16]
    ja .out
    cmp r8,64*1024*1024                ; below M2's VRAM allocation floor
    ja .out
    mov eax,[r14+0x00b80f40]
    mov edx,[r14+0x1704]
    cmp eax,-1
    je .out
    cmp edx,-1
    je .out
    mov [pxe_saved_vreg],eax
    mov [pxe_saved_pbus],edx
    mov dword [pxe_fb_watch],1
.out:
    ret

; GSP-RM can rebind BAR1_BLOCK after the high-security reload. Recover the
; physical VRAM window on a change only. Keep COM1 alive on a bind timeout.
pxe_fb_restore:
    pushfq
    cmp dword [pxe_fb_watch],1
    jne .out
    push rax
    push rcx
    push rdx
    mov rax,[gpu_bar0]
    mov edx,[rax+0x00b80f40]
    mov ecx,[rax+0x1704]
    cmp edx,-1
    je .disable
    cmp ecx,-1
    je .disable
    cmp edx,[pxe_saved_vreg]
    jne .changed
    cmp ecx,[pxe_saved_pbus]
    je .done
.changed:
    sfence
    mov dword [rax+0x00b80f40],0
    mov dword [rax+0x1704],0
    mfence
    mov ecx,1000000
.wait:
    test dword [rax+0x00b80f50],3
    jz .bound
    pause
    dec ecx
    jnz .wait
.disable:
    mov dword [pxe_fb_watch],0
    mov byte [draw_enabled],0
    jmp .done
.bound:
    mov dword [pxe_saved_vreg],0
    mov dword [pxe_saved_pbus],0
    inc dword [pxe_fb_rebinds]
.done:
    pop rdx
    pop rcx
    pop rax
.out:
    popfq
    ret
