# dc_shell -f /job/plugin/synth.tcl. The site file is part of the pinned EDA image.
# Never source a constraints script, file list or setup file submitted by an agent.
source /opt/autochip/dc/site.tcl
foreach key {ac_top ac_files ac_sdc ac_time_to_ns ac_area_limit ac_min_wns_ns} {
    if {![info exists $key]} { error "Missing site variable $key" }
}
if {![llength $ac_files] || ![string match "/opt/autochip/dc/*" [file normalize $ac_sdc]]} {
    error "Invalid RTL list or SDC location"
}
set rtl {}
foreach name $ac_files {
    if {![regexp {^[a-zA-Z0-9_][a-zA-Z0-9_./-]*\.(sv|v)$} $name] || [string first ".." $name] >= 0} {
        error "Invalid site RTL filename"
    }
    set src [file join /source/engineering/design $name]
    if {![file isfile $src]} { error "Required RTL source missing" }
    lappend rtl $src
}
define_design_lib WORK -path ./worklib
if {![analyze -format sverilog $rtl]} { error "analyze failed" }
elaborate $ac_top
current_design $ac_top
if {![link]} { error "link failed" }
read_sdc $ac_sdc
set ac_clock_count [sizeof_collection [get_clocks -quiet *]]
if {$ac_clock_count < 1} { error "No clocks found after read_sdc" }
redirect design.rpt {check_design}
compile_ultra
redirect constraints.rpt {check_timing}
redirect qor.rpt {report_qor}
redirect timing.rpt {report_timing -delay_type max -max_paths 10 -nosplit}
redirect area.rpt {report_area -hierarchy -nosplit}
redirect rules.rpt {report_constraint -all_violators -nosplit}
set fp [open "limits.txt" w]
puts $fp "$ac_time_to_ns $ac_area_limit $ac_min_wns_ns $ac_clock_count"
close $fp
puts "AUTOCHIP_DC_COMPLETE"
exit
