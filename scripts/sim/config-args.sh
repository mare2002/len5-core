#!/usr/bin/env bash
# Translate explicit environment overrides to tool arguments; defaults/derivations live in SV.
set -euo pipefail
kind=${1:-all}
format=${2:-fusesoc}
exclude=${3:-}
for name in "${!CDB_ROW@}"; do
    if [[ $name != CDB_ROW[0-7] ]]; then
        echo "Invalid CDB row $name. Use CDB_ROW0 through CDB_ROW7." >&2
        exit 2
    fi
done
rtl='ALU_RESULT_POLICY MULT_RESULT_POLICY DIV_RESULT_POLICY FPU_RESULT_POLICY NUM_CDB CDB_ROW0 CDB_ROW1 CDB_ROW2 CDB_ROW3 CDB_ROW4 CDB_ROW5 CDB_ROW6 CDB_ROW7 BOOT_VM_MODE BOOT_PC LEN5_MULTIPLE_ISSUES ISSUE_WIDTH ISSUE_DECODE_SPILL_EN LEN5_M_EN LEN5_DIV_EN LEN5_F_EN LEN5_D_EN LEN5_C_EN LEN5_A_EN LEN5_STORE_LOAD_FWD_EN MAX_EU_N ONLY_DOUBLEWORD_MEM_ACCESSES LEN5_CSR_HPMCOUNTERS_EN MMAP_MASK BP_L0_EN BP_L0_ENTRIES BP_L0_TAG_BITS BP_L0_OFFSET_BITS BP_L1_EN BP_L1_SETS BP_L1_WAYS BP_L1_TAG_BITS BP_L1_OFFSET_BITS BP_EBTB_ENTRIES BP_DIR_PRED BP_HISTORY_BITS BP_HISTORY_CAPACITY BP_DIR_ROWS BP_DIR_CTR_BITS BP_TAGE_N BP_TAGE_WEAK_TAGGED_ALT_EN BP_TAGE_WEAK_POLICY BP_RAS_EN BP_BTQ_DEPTH BP_BTQ_ALLOC_WIDTH BPU_HLEN BPU_BTB_BITS RAS_DEPTH FETCH_MEMIF_FIFO_DEPTH FETCH_MEM_DRAIN_ON_FLUSH LOAD_BUFFER_DRAIN_ON_FLUSH FETCH_REQ_SPILL_SKIP FETCH_ANS_SPILL_SKIP IQ_DEPTH LDBUFF_DEPTH STBUFF_DEPTH LSU_SPILL_SKIP LDBUFF_RR_ARBITER LDBUFF_PIPE_DEP_EN ALU_USE_FIFO ALU_FIFO_DEPTH ALU_ISSUE_WIDTH MULT_USE_FIFO MULT_FIFO_DEPTH MULT_ISSUE_WIDTH DIV_USE_FIFO DIV_FIFO_DEPTH DIV_ISSUE_WIDTH FPU_USE_FIFO FPU_FIFO_DEPTH FPU_ISSUE_WIDTH BU_USE_FIFO BU_FIFO_DEPTH BU_ISSUE_WIDTH LSU_USE_FIFO LSU_FIFO_DEPTH LSU_ISSUE_WIDTH LDBUFF_ISSUE_WIDTH STBUFF_ISSUE_WIDTH ALU_NUM_UNITS ALU_RS_DEPTH ALU_SPILL_SKIP ALU_RR_ARBITER MULT_NUM_UNITS MULT_RS_DEPTH LEN5_MULT_SERIAL MULT_PIPE_DEPTH MULT_RR_ARBITER DIV_NUM_UNITS DIV_RS_DEPTH DIV_RR_ARBITER FPU_NUM_UNITS FPU_RS_DEPTH FPU_RR_ARBITER FPU_PIPE_DEPTH FPU_PIPE_CONFIG FPU_SPILL_SKIP BU_RS_DEPTH BU_SPILL_SKIP BU_EX_RR_ARBITER BU_CDB_RR_ARBITER BB_COMMIT_EN BB_MERGE_MODE BB_DEPTH BB_MAX_INSTR BB_MAX_STORES PHYS_REGS CHECKPOINT_DEPTH ROB_DEPTH COMMIT_SPILL_SKIP BPU_INIT_C2B'
tb='MEMORY_BACKEND AXI_CLOCK_HALF_PERIOD_PS IMEM_BASE_ADDR IMEM_SIZE_BYTES IMEM_LATENCY DMEM_BASE_ADDR DMEM_SIZE_BYTES DMEM_LATENCY SERIAL_ADDR EXIT_ADDR SRAM_SIM_INIT'
# Each byte is a physical output. Rank zero occupies the low byte.
# Device availability and pair uniqueness are checked by len5_config_pkg.
encode_cdb_row() {
    local row=$1 pair station port code rank=0 packed=0
    local -a pairs
    [[ $row != *, && $row != ,* && $row != *,,* ]] || return 1
    IFS=, read -r -a pairs <<< "$row"
    (( ${#pairs[@]} > 0 && ${#pairs[@]} <= 8 )) || return 1
    for pair in "${pairs[@]}"; do
        [[ $pair =~ ^([A-Z]+)(\[([0-7])\])?$ ]] || return 1
        station=${BASH_REMATCH[1]}
        port=${BASH_REMATCH[3]:-0}
        case $station in
            NONE) [[ $pair == NONE ]] || return 1; code=0;;
            STORE) code=1;;
            LOAD) code=2;;
            BR) code=3;;
            ALU) code=4;;
            MUL) code=5;;
            DIV) code=6;;
            FPU) code=7;;
            *) return 1;;
        esac
        packed=$((packed | ((code + 8 * port) << (8 * rank))))
        rank=$((rank + 1))
    done
    printf '%u' "$packed"
}

case $kind in rtl) names=$rtl;; tb) names=$tb;; all) names="$rtl $tb";; *) echo "Invalid configuration domain: $kind" >&2; exit 2;; esac
case $format in
    names) echo "$names"; exit 0;;
    fusesoc|verilator) ;;
    *) echo "Invalid configuration format: $format" >&2; exit 2;;
esac
for name in $names; do
    [[ -v $name && ,$exclude, != *,$name,* ]] || continue
    value=${!name}
    if [[ $name == SRAM_SIM_INIT ]]; then
        case $value in none|zeros|ones|random) ;; *) echo 'Invalid SRAM_SIM_INIT' >&2; exit 2;; esac
        if [[ $format == verilator ]]; then printf '%s\n' "-G$name=\"$value\""; else printf '%s\n' "--$name=$value"; fi
        continue
    fi
    if [[ $name == CDB_ROW? && $value =~ ^[A-Za-z] ]]; then
        value=$(encode_cdb_row "$value") || {
            echo "$name must list at most eight comma-separated outputs, e.g. ALU[0],MUL,DIV" >&2
            exit 2
        }
    elif [[ $name == *_RESULT_POLICY ]]; then
        case $value in
            EU_STATIC) value=0;;
            RS_STATIC) value=1;;
            RS_SHARED) value=2;;
            AUTO|RESULT_AUTO) value=3;;
        esac
    elif [[ $name == BB_MERGE_MODE ]]; then
        case $value in
            OFF|BB_MERGE_OFF) value=0;;
            BACKWARD|BB_MERGE_BACKWARD) value=1;;
            FORWARD|BB_MERGE_FORWARD) value=2;;
        esac
    elif [[ $name == FPU_PIPE_CONFIG ]]; then
        case $value in
            BEFORE) value=0;;
            AFTER) value=1;;
            INSIDE) value=2;;
            DISTRIBUTED) value=3;;
        esac
    elif [[ $name == BP_TAGE_WEAK_POLICY ]]; then
        case $value in
            TAGE_ALWAYS_PROVIDER) value=0;;
            TAGE_WEAK_BIM) value=1;;
            TAGE_WEAK_ALTERNATE) value=2;;
            TAGE_WEAK_USELESS) value=3;;
        esac
    else
        case $value in
            true|yes|BARE|LEGACY|MEM_BACKEND_LEGACY) value=0; [[ ${!name} == true || ${!name} == yes ]] && value=1;;
            false|no) value=0;;
            SV39|TC_SRAM|MEM_BACKEND_TC_SRAM) value=1;;
            SV48|AXI_SIM|MEM_BACKEND_AXI_SIM) value=2;;
        esac
    fi
    literal_bits=64
    if [[ $value =~ ^([0-9]+)\'[sS]?([bBoOdDhH])([0-9a-fA-F_]+)$ ]]; then
        literal_bits=${BASH_REMATCH[1]}
        base=${BASH_REMATCH[2],,}
        digits=${BASH_REMATCH[3]//_/}
        [[ $literal_bits -ge 1 && $literal_bits -le 64 ]] || exit 2
        case $base in
            h) value=0x$digits;;
            d) [[ $digits =~ ^[0-9]+$ ]] || exit 2; value=$digits;;
            b) [[ $digits =~ ^[01]{1,64}$ ]] || exit 2; printf -v value '%u' "$((2#$digits))";;
            o) [[ $digits =~ ^[0-7]{1,22}$ ]] || exit 2
               [[ ${#digits} -lt 22 || ${digits:0:1} -le 1 ]] || exit 2
               printf -v value '%u' "$((8#$digits))";;
        esac
    elif [[ $value =~ ^[0-9[:space:]*+/()-]+$ && ! $value =~ ^[0-9]+$ ]]; then
        # Numeric-only arithmetic is safe to evaluate; names/subscripts/commands are rejected.
        value=$((value))
        [[ $value -ge 0 ]] || exit 2
    fi
    if [[ ! $value =~ ^(0[xX][0-9a-fA-F]+|[0-9]+)$ ]]; then
        echo "$name must be an unsigned decimal/hex integer, boolean, or supported enum" >&2; exit 2
    fi
    if [[ $value =~ ^[0-9]+$ ]]; then
        value=${value#"${value%%[!0]*}"}
        value=${value:-0}
    fi
    # printf parses numeric input without evaluating it as shell arithmetic/code.
    printf -v number '%u' "$value" || exit 2
    if [[ $literal_bits -lt 64 && $((number >> literal_bits)) != 0 ]]; then
        echo "$name contains a truncated SV literal" >&2; exit 2
    fi
    width=32
    case $name in CDB_ROW?|BOOT_PC|MMAP_MASK|IMEM_BASE_ADDR|DMEM_BASE_ADDR|SERIAL_ADDR|EXIT_ADDR) width=64;;
        ISSUE_DECODE_SPILL_EN|LDBUFF_PIPE_DEP_EN|BB_COMMIT_EN|BP_*_EN|LEN5_*_EN|LEN5_MULT_SERIAL|ONLY_DOUBLEWORD_MEM_ACCESSES|*_SPILL_SKIP|*_RR_ARBITER|*_DRAIN_ON_FLUSH|*_USE_FIFO) width=1;;
    esac
    if [[ $width != 64 && ( ${#number} -gt 10 || ( ${#number} -eq 10 && $number > 4294967295 ) ) ]]; then
        echo "$name exceeds 32 bits" >&2; exit 2
    fi
    if [[ $width == 1 && $number != 0 && $number != 1 ]] ||
       [[ ( $name == BPU_INIT_C2B || $name == BP_TAGE_WEAK_POLICY || $name == FPU_PIPE_CONFIG || $name == *_RESULT_POLICY ) && $number -gt 3 ]] ||
       [[ ( $name == BOOT_VM_MODE || $name == MEMORY_BACKEND || $name == BP_DIR_PRED || $name == BB_MERGE_MODE ) && $number -gt 2 ]]; then
        echo "Invalid $name: $number" >&2; exit 2
    fi
    if [[ $format == verilator && $name == CDB_ROW? ]]; then
        printf -- "-G%s_HI=32'h%x\n-G%s_LO=32'h%x\n" "$name" "$(( (number >> 32) & 0xffffffff ))" "$name" "$(( number & 0xffffffff ))"
    elif [[ $format == verilator ]]; then
        printf -- "-G%s=%s'h%x\n" "$name" "$width" "$number"
    elif [[ $width == 64 ]]; then
        printf -- '--%s_HI=%u\n--%s_LO=%u\n' "$name" "$(( (number >> 32) & 0xffffffff ))" "$name" "$(( number & 0xffffffff ))"
    else
        printf -- '--%s=%s\n' "$name" "$number"
    fi
done
