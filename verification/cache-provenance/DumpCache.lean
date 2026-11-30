import Cache.Hashing
open Lean Cache.IO Cache.Hashing

def main : IO Unit := CacheM.run do
  let memo ← getHashMemo {}
  let ctx ← read
  let rows ← memo.hashMap.toArray.mapM fun (mod, hash) => do
    let sourceRoot ← getSrcDir ctx.srcSearchPath mod
    let artifact := sourceRoot / LIBDIR / System.mkFilePath (mod.components.map toString) |>.withExtension "olean"
    return Json.mkObj [
      ("module", toJson mod.toString),
      ("cache_file", toJson (CACHEDIR / hash.asLTar).toString),
      ("source_root", toJson sourceRoot.toString),
      ("artifact", toJson artifact.toString)]
  IO.FS.writeFile "/tmp/grh-verify/cache-audit/expected.json" (Json.arr rows).compress
  IO.println s!"{rows.size} expected cache modules"
