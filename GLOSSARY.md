# iPhone Optimisation

Automating iOS battery-life audits and setting changes from macOS via MCP, and benchmarking existing iPhone Mirroring MCP servers against a custom-built tool.

## Language

**Battery Checklist**:
The researched, structured set of iOS settings and diagnostic checks evaluated to identify battery-life improvements on a physical iPhone.
_Avoid_: Todo list, optimisation guide, script

**Control Backend**:
An MCP server that exposes screen observation and input actions for a physical iPhone (initially over macOS iPhone Mirroring, with USB/WDA as a fallback if Mirroring proves insufficient).
_Avoid_: Phone driver, bridge, controller

**Audit Run**:
A read-only execution of the **Battery Checklist** against a **Control Backend** that inspects current iOS settings without changing them and produces a structured report plus performance metrics.
_Avoid_: Dry run, scan, check

**Apply Run**:
A confirmation-gated execution that modifies approved iOS settings on the physical iPhone based on findings from an **Audit Run**.
_Avoid_: Live run, optimisation run, fix mode

**Benchmark Harness**:
The reproducible runner that executes an **Audit Run** against a **Control Backend** with a fixed model and prompt, recording wall-clock time, API calls, token usage, and checklist accuracy.
_Avoid_: Test script, eval runner
