# Vivado launches synthesis and implementation in separate processes.
set_param general.maxThreads 4
if {[info exists ::env(VIVADO_THREADS)]} {
    set threads $::env(VIVADO_THREADS)
    if {$threads ni {1 2 3 4}} {error "VIVADO_THREADS must be 1 through 4"}
    set_param general.maxThreads $threads
}
set_param synth.maxThreads [get_param general.maxThreads]
puts "Vivado thread limit [get_param general.maxThreads], synthesis [get_param synth.maxThreads]"
