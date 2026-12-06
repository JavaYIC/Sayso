using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Windows.Foundation;
using Windows.Media;
using Windows.Media.Control;

namespace Shenggao.Native
{
    // The overlay serializes Start and Stop with its recording token.
    internal sealed class DictationMediaPause
    {
        private Task pending = Task.FromResult(false);
        private TaskCompletionSource<bool> finished;

        internal void Start()
        {
            Stop();
            var previous = pending;
            var capture = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            finished = capture;
            pending = Task.Run(async () => {
                await previous.ConfigureAwait(false);
                if (!capture.Task.IsCompleted)
                    await PausePlaying(capture.Task).ConfigureAwait(false);
            });
        }

        internal void Stop()
        {
            if (finished == null) return;
            finished.TrySetResult(true);
            finished = null;
        }

        internal void WaitForRelease()
        {
            // An unresponsive media app must not keep Sayso open.
            pending.Wait(TimeSpan.FromMilliseconds(750));
        }

        private static async Task<T> Request<T>(IAsyncOperation<T> operation)
        {
            using (var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(2)))
                return await operation.AsTask(timeout.Token).ConfigureAwait(false);
        }

        private static async Task PausePlaying(Task finished)
        {
            try {
                var manager = await Request(GlobalSystemMediaTransportControlsSessionManager.RequestAsync())
                    .ConfigureAwait(false);
                if (finished.IsCompleted) return;
                var sessions = new List<Task>();
                foreach (var session in manager.GetSessions())
                    sessions.Add(PauseSession(session, finished));
                await Task.WhenAll(sessions).ConfigureAwait(false);
            }
            catch (Exception) {
                // Windows media integration is optional for dictation.
            }
        }

        private static async Task PauseSession(GlobalSystemMediaTransportControlsSession session, Task finished)
        {
            try {
                var playback = session.GetPlaybackInfo();
                if (playback == null || playback.PlaybackStatus != GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing
                    || !playback.Controls.IsPauseEnabled || playback.PlaybackType == MediaPlaybackType.Video
                    || playback.PlaybackType == MediaPlaybackType.Image || finished.IsCompleted)
                    return;

                if (!await Request(session.TryPauseAsync()).ConfigureAwait(false)) return;
                await finished.ConfigureAwait(false);
                playback = session.GetPlaybackInfo();
                if (playback != null && playback.PlaybackStatus == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Paused
                    && playback.Controls.IsPlayEnabled)
                    await Request(session.TryPlayAsync()).ConfigureAwait(false);
            }
            catch (Exception) {
                // A player may exit or drop its session while recording.
            }
        }
    }
}
