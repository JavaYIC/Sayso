using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;

namespace Shenggao.Native
{
    internal sealed class DictationCorrectionWatch
    {
        internal const int MaximumEditorLength = 4096;
        private const int BaselineMilliseconds = 120;
        private const int BrowserBaselineMilliseconds = 170;
        private const int VerifyMilliseconds = 1000;
        private const int WatchMilliseconds = 12000;
        private const int QuietMilliseconds = 900;
        private const int ProviderRetryMilliseconds = 350;
        private const int ReplacementGraceMilliseconds = 1600;
        private const int SampleMilliseconds = 100;

        private readonly object sync = new object();
        private readonly Action<string> learned;
        private readonly Action<string> trace;
        private readonly Queue<string> traceQueue;
        private bool traceScheduled;
        private Observation active;
        private bool busy;

        internal DictationCorrectionWatch(Action<string> learned, Action<string> trace = null)
        {
            this.learned = learned;
            this.trace = trace;
            if (trace != null) traceQueue = new Queue<string>();
        }

        // All callers use fixed status names. Only a single consumer invokes the
        // optional bridge, with no observation/UI locks held.
        internal void Trace(string status)
        {
            if (traceQueue == null) return;
            lock (traceQueue) {
                if (traceQueue.Count >= 64) traceQueue.Dequeue();
                traceQueue.Enqueue(status);
                if (!traceScheduled) traceScheduled = ThreadPool.QueueUserWorkItem(DrainTrace);
            }
        }

        private void DrainTrace(object _)
        {
            while (true) {
                string status;
                lock (traceQueue) {
                    if (traceQueue.Count == 0) {
                        traceScheduled = false;
                        return;
                    }
                    status = traceQueue.Dequeue();
                }
                try { trace(status); }
                catch (Exception) { }  // Diagnostics must not affect dictation.
            }
        }

        internal sealed class Observation
        {
            internal readonly FocusedInput Target;
            internal readonly string Original;
            internal readonly Action<string> Report;
            internal bool Ready, Inserted;
            internal volatile bool Cancelled;

            internal Observation(FocusedInput target, string text, Action<string> report)
            {
                Target = target;
                Original = target.NormalizeCorrectionText(text);
                Report = report;
            }

            internal int BaselineTimeout { get { return Target.IsBrowser ? BrowserBaselineMilliseconds : BaselineMilliseconds; } }
        }

        internal Observation Begin(FocusedInput target, string text)
        {
            Trace("prepare");
            if (learned == null || target == null || text.Length > MaximumEditorLength) {
                Trace(learned == null ? "prepare_no_callback" : target == null ? "prepare_no_target" : "prepare_too_long");
                return null;
            }
            Observation observation;
            lock (sync) {
                // A stalled accessibility provider must never accumulate workers.
                if (busy) {
                    Trace("prepare_busy");
                    return null;
                }
                busy = true;
                active = observation = new Observation(target, text, trace == null ? (Action<string>)null : Trace);
                var worker = new Thread(() => Run(observation)) { IsBackground = true, Name = "Sayso correction" };
                try {
                    worker.SetApartmentState(ApartmentState.MTA);
                    worker.Start();
                } catch (SystemException) {
                    active = null;
                    busy = false;
                    Trace("worker_start_failed");
                    return null;
                }
            }
            return observation;
        }

        internal static Observation WaitForBaseline(Observation observation)
        {
            if (observation == null) return null;
            lock (observation) {
                var elapsed = Stopwatch.StartNew();
                while (!observation.Ready && !observation.Cancelled) {
                    int remaining = observation.BaselineTimeout - (int)elapsed.ElapsedMilliseconds;
                    if (remaining <= 0) break;
                    Monitor.Wait(observation, remaining);
                }
                if (observation.Ready && !observation.Cancelled) return observation;
                if (!observation.Cancelled && observation.Report != null) observation.Report("baseline_timeout");
                observation.Cancelled = true;
                Monitor.PulseAll(observation);
                return null;
            }
        }

        internal void Confirm(Observation observation, bool inserted)
        {
            if (observation == null) return;
            lock (observation) {
                if (observation.Cancelled) return;
                observation.Inserted = inserted;
                observation.Cancelled = !inserted;
                Trace(inserted ? "insertion_reported" : "insertion_not_sent");
                Monitor.PulseAll(observation);
            }
        }

        internal void Cancel()
        {
            lock (sync) {
                if (active == null) return;
                lock (active) {
                    if (!active.Cancelled) Trace("watch_cancelled");
                    active.Cancelled = true;
                    Monitor.PulseAll(active);
                }
                active = null;
            }
        }

        private void Run(Observation observation)
        {
            try {
                var before = ReadBaseline(observation);
                lock (observation) {
                    if (before == null || observation.Cancelled) {
                        if (!observation.Cancelled) Trace("baseline_unreadable");
                        observation.Cancelled = true;
                        Monitor.PulseAll(observation);
                        return;
                    }
                    observation.Ready = true;
                    Trace("baseline_ready");
                    Monitor.PulseAll(observation);
                    if (!observation.Inserted && !observation.Cancelled) Monitor.Wait(observation, 2000);
                    if (!observation.Inserted && !observation.Cancelled) Trace("insertion_confirmation_timeout");
                    if (!observation.Inserted || observation.Cancelled) return;
                }

                var elapsed = Stopwatch.StartNew();
                Fragment fragment = null;
                string original = null, lastRevision = null;
                long verifiedAt = 0, lastChange = 0, selectedAt = 0, emptySince = -1, missingSince = -1;
                int selectionStart = -1, selectionLength = 0;
                bool reportedSelectionBlock = false, reportedRejection = false;

                while (!observation.Cancelled) {
                    var current = observation.Target.ReadCorrectionSnapshot(MaximumEditorLength);
                    long now = elapsed.ElapsedMilliseconds;
                    if (observation.Cancelled) return;
                    if (fragment == null ? now > VerifyMilliseconds : now - verifiedAt > WatchMilliseconds) {
                        Trace(fragment == null ? "insertion_proof_timeout" : "expired");
                        return;
                    }
                    if (current == null) {
                        if (missingSince < 0) {
                            missingSince = now;
                            Trace("read_gap");
                        }
                        if (now - missingSince >= ProviderRetryMilliseconds ||
                            !observation.Target.CanRetryCorrectionRead()) {
                            if (trace != null) Trace(observation.Target.HasSameWindowFocus() ? "editor_read_lost" : "focus_lost");
                            return;
                        }
                        Thread.Sleep(SampleMilliseconds);
                        continue;
                    }
                    if (missingSince >= 0) {
                        lastChange = now;
                        missingSince = -1;
                        Trace("read_recovered");
                    }
                    if (fragment == null) {
                        fragment = Fragment.Prove(before, observation.Original, current.Text,
                                                  observation.Target.IsBrowser, out original);
                        if (fragment != null) {
                            verifiedAt = now;
                            before = null;
                            Trace("insertion_proved");
                        }
                    }
                    if (fragment != null) {
                        string revised = fragment.Extract(current.Text);
                        if (revised == null) {
                            Trace("anchors_lost");
                            return;
                        }
                        if (revised.Length == 0) {
                            // A recently selected insertion can be briefly empty during replacement.
                            // An empty whole draft is indistinguishable from Send or Clear.
                            if (!fragment.HasContext || selectionStart != 0 || selectionLength != original.Length ||
                                now - selectedAt > ReplacementGraceMilliseconds) {
                                Trace("fragment_cleared");
                                return;
                            }
                            if (emptySince < 0) {
                                emptySince = now;
                                Trace("replacement_empty");
                            }
                            if (now - emptySince > ReplacementGraceMilliseconds) {
                                Trace("replacement_timeout");
                                return;
                            }
                            lastRevision = null;
                            Thread.Sleep(SampleMilliseconds);
                            continue;
                        }
                        emptySince = -1;
                        if (revised == original) {
                            int relativeStart = current.SelectionStart - fragment.Start;
                            if (current.SelectionLength > 0 && relativeStart >= 0 &&
                                relativeStart + current.SelectionLength <= original.Length) {
                                selectionStart = relativeStart;
                                selectionLength = current.SelectionLength;
                                selectedAt = now;
                            } else {
                                selectionStart = -1;
                                selectionLength = 0;
                            }
                        }
                        if (revised != lastRevision) {
                            if (revised != original) Trace("observed_revision");
                            else if (lastRevision != null) Trace("revision_reverted");
                            lastRevision = revised;
                            lastChange = now;
                            reportedSelectionBlock = false;
                            reportedRejection = false;
                        } else if (revised != original && now - lastChange >= QuietMilliseconds) {
                            if (current.SelectionLength != 0) {
                                if (!reportedSelectionBlock) Trace("selection_blocked");
                                reportedSelectionBlock = true;
                            } else {
                                var word = DictationCorrection.Find(original, revised, selectionStart, selectionLength);
                                if (!String.IsNullOrEmpty(word) && !observation.Cancelled) {
                                    Trace("candidate_matched");
                                    learned(word);
                                    Trace("learned");
                                    return;
                                }
                                if (!reportedRejection && !observation.Cancelled) Trace("candidate_rejected");
                                reportedRejection = true;
                            }
                        }
                    }
                    Thread.Sleep(SampleMilliseconds);
                }
            } catch (Exception) {
                // A provider or the app window can disappear at any point.
                Trace("watch_failed");
            } finally {
                lock (sync) {
                    if (active == observation) active = null;
                    busy = false;
                }
            }
        }

        private static FocusedInput.CorrectionSnapshot ReadBaseline(Observation observation)
        {
            var target = observation.Target;
            var elapsed = Stopwatch.StartNew();
            while (!observation.Cancelled) {
                var state = target.ReadCorrectionSnapshot(MaximumEditorLength);
                if (state != null || elapsed.ElapsedMilliseconds >= observation.BaselineTimeout ||
                    !target.CanRetryCorrectionRead()) return state;
                Thread.Sleep(12);
            }
            return null;
        }

        private sealed class Fragment
        {
            private readonly string left, right;
            private readonly int terminalBreaks;
            internal int Start { get { return left.Length; } }
            internal bool HasContext { get { return !String.IsNullOrWhiteSpace(left) || !String.IsNullOrWhiteSpace(right); } }

            private Fragment(string left, string right, int terminalBreaks = 0)
            {
                this.left = left;
                this.right = right;
                this.terminalBreaks = terminalBreaks;
            }

            internal string Extract(string text)
            {
                text = TrimTerminalBreaks(text, terminalBreaks);
                if (text.Length < left.Length + right.Length || !text.StartsWith(left, StringComparison.Ordinal) ||
                    !text.EndsWith(right, StringComparison.Ordinal)) return null;
                return text.Substring(left.Length, text.Length - left.Length - right.Length);
            }

            internal static Fragment Prove(FocusedInput.CorrectionSnapshot before, string insert, string actual,
                                           bool rich, out string observed)
            {
                // An empty rich editor can add or remove an accessible paragraph
                // terminator during editing. Never turn that placeholder into an anchor.
                if (rich && before.SelectionLength == 0 && !insert.EndsWith("\n", StringComparison.Ordinal) &&
                    TrimTerminalBreaks(before.Text, 2).Length == 0) {
                    var empty = new FocusedInput.CorrectionSnapshot("", 0);
                    var blankInsert = Prove(empty, insert, actual, true, 2, out observed);
                    if (blankInsert != null) return blankInsert;
                }
                var direct = Prove(before, insert, actual, false, 0, out observed);
                if (direct != null || !rich) return direct;
                var paragraphs = Prove(before, insert, actual, true, 0, out observed);
                if (paragraphs != null || insert.EndsWith("\n", StringComparison.Ordinal)) return paragraphs;

                // Readback can expose one extra terminator for an editable block, especially
                // its empty placeholder. Try the exact representation first, then omit just one.
                if (actual.EndsWith("\n", StringComparison.Ordinal)) {
                    var withoutTerminator = Prove(before, insert, actual, true, 1, out observed);
                    if (withoutTerminator != null) return withoutTerminator;
                }
                if (!before.Text.EndsWith("\n", StringComparison.Ordinal)) return null;
                int length = before.Text.Length - 1;
                if (before.SelectionLength > 0 && before.SelectionStart + before.SelectionLength > length) return null;
                var trimmed = new FocusedInput.CorrectionSnapshot(before.Text.Substring(0, length),
                    Math.Min(before.SelectionStart, length), before.SelectionLength);
                var withTrimmedBaseline = Prove(trimmed, insert, actual, true, 0, out observed);
                return withTrimmedBaseline != null || !actual.EndsWith("\n", StringComparison.Ordinal)
                    ? withTrimmedBaseline : Prove(trimmed, insert, actual, true, 1, out observed);
            }

            private static Fragment Prove(FocusedInput.CorrectionSnapshot before, string insert, string actual,
                                          bool allowParagraphs, int terminalBreaks, out string observed)
            {
                observed = null;
                if (before.SelectionStart >= 0) {
                    var fragment = new Fragment(before.Text.Substring(0, before.SelectionStart),
                        before.Text.Substring(before.SelectionStart + before.SelectionLength), terminalBreaks);
                    var candidate = fragment.Extract(actual);
                    if (candidate == insert || (allowParagraphs && SameParagraphText(insert, candidate))) {
                        observed = candidate;
                        return fragment;
                    }
                    return null;
                }
                // A provider with a value but no selection can only prove an
                // insertion when removing that string reverses a unique change.
                actual = TrimTerminalBreaks(actual, terminalBreaks);
                if (insert.Length == 0) return null;
                if (actual.Length != before.Text.Length + insert.Length) return null;
                int match = -1;
                for (int i = actual.IndexOf(insert, StringComparison.Ordinal); i >= 0;
                    i = actual.IndexOf(insert, i + 1, StringComparison.Ordinal)) {
                    if (actual.Remove(i, insert.Length) != before.Text) continue;
                    if (match >= 0) return null;
                    match = i;
                }
                if (match < 0) return null;
                observed = insert;
                return new Fragment(actual.Substring(0, match), actual.Substring(match + insert.Length), terminalBreaks);
            }

            private static string TrimTerminalBreaks(string text, int maximum)
            {
                int length = text.Length;
                while (maximum-- > 0 && length > 0 && text[length - 1] == '\n') length--;
                return length == text.Length ? text : text.Substring(0, length);
            }

            private static bool SameParagraphText(string insert, string candidate)
            {
                if (candidate == null) return false;
                int i = 0, j = 0;
                while (i < insert.Length && j < candidate.Length) {
                    if (insert[i] != candidate[j]) return false;
                    if (insert[i] != '\n') {
                        i++;
                        j++;
                        continue;
                    }
                    int first = i, second = j;
                    while (i < insert.Length && insert[i] == '\n') i++;
                    while (j < candidate.Length && candidate[j] == '\n') j++;
                    // Renderers differ on whether a paragraph boundary includes a blank line.
                    if (i - first > 2 || j - second > 2) return false;
                }
                return i == insert.Length && j == candidate.Length;
            }
        }
    }
}
