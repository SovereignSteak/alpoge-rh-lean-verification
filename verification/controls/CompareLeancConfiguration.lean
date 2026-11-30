/- Diagnostic only: identify the Leanc launcher configuration difference.
No stored artifact is changed and no proof is checked using a substituted value. -/
import Lean
open Lean
deriving instance BEq for QuotKind, QuotVal, InductiveVal, ConstantInfo

def main (args : List String) : IO UInt32 := do
  let [left, right] := args | throw <| IO.userError "expected two Leanc.olean paths"
  let a ← readModuleDataParts #[left]
  let b ← readModuleDataParts #[right]
  unless a.size == 1 && b.size == 1 do throw <| IO.userError "unexpected parts"
  let some (a, _) := a[0]? | throw <| IO.userError "missing local module"
  let some (b, _) := b[0]? | throw <| IO.userError "missing official module"
  unless a.imports == b.imports && a.isModule == b.isModule && a.constNames == b.constNames do
    throw <| IO.userError "module metadata differs"
  let mut changed := 0
  let mut allEqual := true
  for ci in a.constants do
    let some cj := b.constants.find? (·.name == ci.name)
      | throw <| IO.userError "missing declaration"
    if ci != cj then
      changed := changed + 1
      unless ci.name == `main do throw <| IO.userError "unexpected changed declaration"
      let .defnInfo info := ci | throw <| IO.userError "main is not a definition"
      let value := info.value.replace fun e => match e with
        | .lit (.strVal "/usr/bin/cc") => some (.lit (.strVal "ROOT/bin/clang"))
        | _ => none
      allEqual := allEqual && (ConstantInfo.defnInfo {info with value} == cj)
  let accepted := changed == 1 && allEqual
  IO.println <| (Json.mkObj [
    ("accepted_diagnostic", toJson accepted), ("changed_declarations", toJson changed),
    ("declarations", toJson a.constants.size),
    ("local_compiler_literal", toJson "/usr/bin/cc"),
    ("official_compiler_literal", toJson "ROOT/bin/clang"),
    ("scope", toJson "Exact ConstantInfo comparison after only this in-memory string-literal substitution. No file changed; this is not a proof check.")]).compress
  return if accepted then 0 else 1
