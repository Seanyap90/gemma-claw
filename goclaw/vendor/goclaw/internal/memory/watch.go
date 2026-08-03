package memory

import (
	"log/slog"
	"path/filepath"
	"time"

	"github.com/fsnotify/fsnotify"
)

// StartWatch watches the memory entries directory and rebuilds the in-memory
// BM25 index whenever files change on disk. Without this, entries written
// directly to entries/ by an external tool (e.g. the transcription wrapper)
// are only indexed at process startup and stay invisible to Search until a
// restart. Mirrors the debounce pattern used by the config watcher.
func (m *Manager) StartWatch() error {
	entriesDir := filepath.Join(m.baseDir, "entries")

	fw, err := fsnotify.NewWatcher()
	if err != nil {
		return err
	}
	if err := fw.Add(entriesDir); err != nil {
		fw.Close()
		return err
	}

	go func() {
		var debounce *time.Timer
		for {
			select {
			case event, ok := <-fw.Events:
				if !ok {
					return
				}
				if event.Op&(fsnotify.Write|fsnotify.Create|fsnotify.Remove|fsnotify.Rename) != 0 {
					if debounce != nil {
						debounce.Stop()
					}
					debounce = time.AfterFunc(500*time.Millisecond, func() {
						if err := m.Load(); err != nil {
							slog.Error("memory reload failed", "error", err)
							return
						}
						slog.Info("memory reloaded after disk change")
					})
				}
			case err, ok := <-fw.Errors:
				if !ok {
					return
				}
				slog.Error("memory watcher error", "error", err)
			}
		}
	}()

	slog.Info("memory watcher started", "dir", entriesDir)
	return nil
}
