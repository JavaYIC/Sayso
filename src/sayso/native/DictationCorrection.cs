using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

namespace Shenggao.Native
{
    internal static class DictationCorrection
    {
        private const int MaxChange = 12;
        private static readonly Regex HanTerm = new Regex(@"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{2,8}\z");
        private static readonly Regex SpelledTerm = new Regex(
            @"^[\p{Ll}\p{Lu}\p{Lt}][\p{Ll}\p{Lu}\p{Lt}\p{M}\d_'’+#-]{1,31}\z");
        private static readonly Regex CalendarTerm = new Regex(
            @"^(?:今[天晚早]|昨[天晚]|明[天晚早]|[前后]天|[本上下]周|(?:星期|周|礼拜)[一二三四五六日天]|[零一二两三四五六七八九十百千万]+$)");
        private const string CommonSurnames =
            "王李张刘陈杨黄赵吴周徐孙马朱胡林郭何高罗郑梁谢宋唐许韩邓曹彭曾肖田董潘袁蔡蒋余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺毛顾龚邵万钱戴莫孔施兰关纪欧向";
        private static readonly string[] CompoundSurnames =
            { "欧阳", "诸葛", "司马", "上官", "司徒", "东方", "夏侯", "令狐", "慕容", "皇甫", "尉迟", "公孙" };
        private const string NameIntroducers = "叫找问给与跟和是让请见约向";

        internal static string Find(string original, string revised, int selectionStart = -1, int selectionLength = 0)
        {
            if (String.IsNullOrWhiteSpace(original) || String.IsNullOrWhiteSpace(revised)) return null;
            int left = 0;
            while (left < original.Length && left < revised.Length && original[left] == revised[left]) left++;
            if (left == original.Length && left == revised.Length) return null;
            int oldEnd = original.Length, newEnd = revised.Length;
            while (oldEnd > left && newEnd > left && original[oldEnd - 1] == revised[newEnd - 1]) {
                oldEnd--;
                newEnd--;
            }
            if (oldEnd - left > MaxChange || newEnd - left > MaxChange) return null;

            int delta = newEnd - oldEnd;
            var hanName = FindHanName(original, revised, left, oldEnd, newEnd);
            if (hanName != null) return hanName;
            if (selectionStart >= 0 && selectionStart <= left && selectionLength > 0
                && selectionLength <= original.Length - selectionStart
                && selectionStart + selectionLength >= oldEnd && selectionLength + delta > 0) {
                var selected = CheckTerm(original.Substring(selectionStart, selectionLength),
                    revised.Substring(selectionStart, selectionLength + delta), true);
                if (selected != null) return selected;
            }

            // Explicit punctuation around a title or name supplies its word boundary.
            var quoted = QuotedTerm(original, revised, left, oldEnd, newEnd);
            if (quoted != null) return quoted;

            if (left == original.Length || left == revised.Length) return null;
            int oldStart = WordStart(original, left), newStart = WordStart(revised, left);
            int oldWordEnd = WordEnd(original, oldEnd), newWordEnd = WordEnd(revised, newEnd);
            if (oldStart == newStart && newWordEnd == oldWordEnd + delta) {
                var spelled = CheckTerm(original.Substring(oldStart, oldWordEnd - oldStart),
                    revised.Substring(newStart, newWordEnd - newStart), false);
                if (spelled != null) return spelled;
            }

            // A short standalone Han term has natural bounds even without an observed selection.
            return CheckTerm(original.Trim().TrimEnd('。', '.', '！', '!', '？', '?'),
                revised.Trim().TrimEnd('。', '.', '！', '!', '？', '?'), false);
        }

        private static string FindHanName(string original, string revised, int left, int oldEnd, int newEnd)
        {
            int changed = newEnd - left;
            if (oldEnd != newEnd || changed < 1 || changed > 2 || left == 0) return null;
            for (int i = left; i < newEnd; i++) {
                if (!IsHan(original[i]) || !IsHan(revised[i])) return null;
            }
            // An unchanged surname plus one or two closely bounded given characters
            // distinguishes a name correction from an arbitrary same-sounding substring.
            string match = null;
            for (int start = Math.Max(0, left - 3); start < left; start++) {
                int surnameLength = SurnameLength(revised, start, left);
                if (surnameLength == 0) continue;
                bool startsAfterCue = start == 0 || !IsHan(revised[start - 1]) ||
                    NameIntroducers.IndexOf(revised[start - 1]) >= 0 ||
                    revised.Substring(0, start).EndsWith("联系", StringComparison.Ordinal) ||
                    revised.Substring(0, start).EndsWith("通知", StringComparison.Ordinal);
                int givenStart = start + surnameLength;
                for (int end = newEnd; end <= Math.Min(revised.Length, givenStart + 2); end++) {
                    int givenLength = end - givenStart;
                    if (givenLength < 1) continue;
                    bool endsAtBoundary = end == revised.Length || !IsHan(revised[end]);
                    if (changed == 1 && (!startsAfterCue || !endsAtBoundary)) continue;
                    if (changed == 2 && !startsAfterCue && !endsAtBoundary) continue;
                    string after = revised.Substring(start, end - start);
                    if (!HanTerm.IsMatch(after) || !SamePinyin(original.Substring(start, end - start), after)) continue;
                    if (match != null && match != after) return null;
                    match = after;
                }
            }
            return match;
        }

        private static int SurnameLength(string value, int start, int changedStart)
        {
            if (changedStart - start >= 2) {
                foreach (var surname in CompoundSurnames) {
                    if (String.CompareOrdinal(value, start, surname, 0, 2) == 0) return 2;
                }
            }
            return CommonSurnames.IndexOf(value[start]) >= 0 ? 1 : 0;
        }

        private static bool IsHan(char ch)
        {
            return (ch >= '\u3400' && ch <= '\u4dbf') || (ch >= '\u4e00' && ch <= '\u9fff') ||
                (ch >= '\uf900' && ch <= '\ufaff');
        }

        [DllImport("icu.dll", CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern IntPtr utrans_openU(string id, int length, int direction, IntPtr rules,
            int rulesLength, IntPtr parseError, ref int error);

        [DllImport("icu.dll", CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern void utrans_transUChars(IntPtr transform, StringBuilder text, ref int length,
            int capacity, int start, ref int end, ref int error);

        [DllImport("icu.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        private static extern void utrans_close(IntPtr transform);

        private static bool SamePinyin(string before, string after)
        {
            try {
                int error = 0;
                var transform = utrans_openU("Han-Latin; Latin-ASCII", -1, 0, IntPtr.Zero, 0, IntPtr.Zero, ref error);
                if (transform == IntPtr.Zero) return false;
                try {
                    if (error > 0) return false;
                    string from = Pinyin(transform, before), to = Pinyin(transform, after);
                    return from != null && from == to;
                } finally {
                    utrans_close(transform);
                }
            } catch (DllNotFoundException) { return false; }
              catch (EntryPointNotFoundException) { return false; }
        }

        private static string Pinyin(IntPtr transform, string name)
        {
            var buffer = new StringBuilder(name, 96);
            int length = name.Length, end = length, error = 0;
            utrans_transUChars(transform, buffer, ref length, buffer.Capacity, 0, ref end, ref error);
            return error <= 0 && length > 0 && length < buffer.Capacity ? buffer.ToString() : null;
        }

        private static string QuotedTerm(string original, string revised, int left, int oldEnd, int newEnd)
        {
            const string openQuotes = "《「『“\"";
            const string closeQuotes = "》」』”\"";
            for (int i = left - 1; i >= 0 && left - i <= MaxChange; i--) {
                int quote = openQuotes.IndexOf(original[i]);
                if (quote < 0) continue;
                int close = original.IndexOf(closeQuotes[quote], i + 1);
                int revisedClose = close + newEnd - oldEnd;
                if (close < oldEnd || close - i > MaxChange || revisedClose >= revised.Length
                    || revised[revisedClose] != closeQuotes[quote]) return null;
                return CheckTerm(original.Substring(i + 1, close - i - 1),
                    revised.Substring(i + 1, revisedClose - i - 1), true);
            }
            return null;
        }

        private static bool WordCharacter(char ch)
        {
            return Char.ToUpperInvariant(ch) != Char.ToLowerInvariant(ch) || Char.IsDigit(ch)
                || Char.GetUnicodeCategory(ch) == System.Globalization.UnicodeCategory.NonSpacingMark
                || "_'’+#-".IndexOf(ch) >= 0;
        }

        private static int WordStart(string text, int start)
        {
            while (start > 0 && WordCharacter(text[start - 1])) start--;
            return start;
        }

        private static int WordEnd(string text, int end)
        {
            while (end < text.Length && WordCharacter(text[end])) end++;
            return end;
        }

        private static string CheckTerm(string before, string after, bool bounded)
        {
            if (before == after) return null;
            bool originalHan = HanTerm.IsMatch(before), revisedHan = HanTerm.IsMatch(after);
            if (originalHan && revisedHan) {
                if (CalendarTerm.IsMatch(before) || CalendarTerm.IsMatch(after)) return null;
                int limit = bounded ? 2 : 1;
                if (!bounded && (before.Length > 4 || after.Length > 4)) return null;
                return NearbySpelling(before, after, limit) || SamePinyin(before, after) ? after : null;
            }
            if (!SpelledTerm.IsMatch(after)) return null;
            if (originalHan && Char.IsUpper(after[0])) return after;
            if (!SpelledTerm.IsMatch(before)) return null;
            // Two unrelated words usually represent a change of meaning.
            return NearbySpelling(before.ToUpperInvariant(), after.ToUpperInvariant(),
                Math.Min(2, Math.Max(before.Length, after.Length) / 3)) ? after : null;
        }

        private static bool NearbySpelling(string before, string after, int limit)
        {
            if (Math.Abs(before.Length - after.Length) > limit) return false;
            var previous = new int[after.Length + 1];
            var current = new int[after.Length + 1];
            for (int j = 0; j <= after.Length; j++) previous[j] = j;
            for (int i = 1; i <= before.Length; i++) {
                current[0] = i;
                for (int j = 1; j <= after.Length; j++)
                    current[j] = Math.Min(Math.Min(current[j - 1] + 1, previous[j] + 1),
                        previous[j - 1] + (before[i - 1] == after[j - 1] ? 0 : 1));
                var completed = previous;
                previous = current;
                current = completed;
            }
            return previous[after.Length] <= limit;
        }
    }
}
