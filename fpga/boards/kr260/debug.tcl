# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
set hw $::env(FPGA_HW)
source $hw/config/map.tcl

proc select_ps {} {
    # targets -set fails on an empty or ambiguous match.
    targets -set -filter {name == "PSU"} -timeout 10
}
proc select_a53 {} {
    targets -set -filter {name == "Cortex-A53 #0"} -timeout 10
}
proc read32 {address} {
    return [expr {[lindex [mrd -value -size w $address] 0] & 0xffffffff}]
}
proc verify_runner {} {
    global PL_BASE REG_ID RUNNER_ID REG_VERSION RUNNER_VERSION REG_FREQ_MHZ FREQ_MHZ
    global REG_LATENCY IMEM_LATENCY DMEM_LATENCY REG_STATUS STATUS_READY
    global REG_IMEM_SIZE REG_DMEM_SIZE IMEM_SIZE_BYTES DMEM_SIZE_BYTES
    global REG_SESSION REG_RUNS REG_IMPL RAM_IMPL
    select_ps
    if {([read32 0xff5e0200] & 0x10f) != 0x100} {
        error "Expected volatile JTAG boot override. Run make program once first."
    }
    if {[fpga -state] ne "FPGA is configured"} {error "No configured PL. Run make program once first."}
    foreach {reg expected} [list $REG_ID $RUNNER_ID $REG_VERSION $RUNNER_VERSION \
            $REG_FREQ_MHZ $FREQ_MHZ $REG_LATENCY [expr {($DMEM_LATENCY << 16) | $IMEM_LATENCY}] \
            $REG_IMPL $RAM_IMPL $REG_IMEM_SIZE $IMEM_SIZE_BYTES $REG_DMEM_SIZE $DMEM_SIZE_BYTES] {
        set value [read32 [expr {$PL_BASE + $reg}]]
        if {$value != $expected} {
            error [format "Incorrect PL register at +0x%x (got 0x%x, expected 0x%x). Check hardware selection." $reg $value $expected]
        }
    }
    if {!([read32 [expr {$PL_BASE + $REG_STATUS}]] & $STATUS_READY)} {
        error "LEN5 is busy. Wait for the current suite to finish."
    }
    puts "PL session [read32 [expr {$PL_BASE + $REG_SESSION}]], starts [read32 [expr {$PL_BASE + $REG_RUNS}]]"
}
