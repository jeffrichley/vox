# PROTOTYPE: a Mac app that bundles the Python Daemon

Throwaway code for [Prototype a Mac app that bundles the Python Daemon](https://github.com/jeffrichley/vox/issues/100). Never merged. Apple Silicon only. Needs uv, Xcode's command line tools, and the speech model the `speak-loop` prototype downloads.

```sh
./build.sh 1                                       # -> build/1/vox.app, 180 MB
mkdir -p ~/Applications && ditto build/1/vox.app ~/Applications/vox.app
open ~/Applications/vox.app                        # hold right Shift, talk, let go
```

To test an update: `./build.sh 2`, quit the app, delete the old copy, `ditto` the new one over.
To start over: `tccutil reset All dev.vox.prototype.bundle` (always with the bundle ID).
`touch ~/.vox-app-prototype-wipe-me/ask-input-monitoring` makes it ask for Input Monitoring too.

`build/signing` holds the local certificate. Delete it and the next build counts as a different app.
