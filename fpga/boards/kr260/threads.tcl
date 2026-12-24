# Vivado launches synthesis and implementation in separate processes.
if {[info exists ::env(VIVADO_THREADS)]} {
    set threads $::env(VIVADO_THREADS)
    if {$threads ni {1 2 3 4 5 6 7 8}} {error "VIVADO_THREADS must be 1 through 8"}
    set_param general.maxThreads $threads
    set_param synth.maxThreads $threads
}
puts "Vivado thread limit [get_param general.maxThreads], synthesis [get_param synth.maxThreads]"
