import { Pressable, StyleSheet, Text, TextInput, View, type TextInputProps } from "react-native";
import type { ReactNode } from "react";

export const ink = "#172d32", green = "#086c58", red = "#a23225";
export const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: "#f7f7f0" },
  content: { gap: 18, padding: 20, paddingBottom: 60 },
  heading: { fontSize: 30, fontWeight: "800", color: ink, letterSpacing: -0.6 },
  title: { fontSize: 18, fontWeight: "700", color: ink },
  body: { fontSize: 16, lineHeight: 24, color: ink },
  hint: { fontSize: 14, lineHeight: 21, color: "#506265" },
  error: { color: red, lineHeight: 22, fontSize: 15 },
  label: { color: green, fontWeight: "700", fontSize: 13, letterSpacing: 1.1 },
  row: { flexDirection: "row", gap: 8, alignItems: "center", flexWrap: "wrap" },
  panel: { backgroundColor: "white", padding: 17, borderRadius: 20, gap: 12,
    borderColor: "#e0e5dd", borderWidth: 1 },
  button: { paddingHorizontal: 14, paddingVertical: 9, minHeight: 48, maxWidth: "100%", borderRadius: 13, alignItems: "center", justifyContent: "center" },
  input: { padding: 13, minHeight: 50, borderRadius: 12, borderColor: "#bac9c3", borderWidth: 1,
    backgroundColor: "#fcfdfb", fontSize: 16, color: ink },
  divider: { borderTopColor: "#d9e1db", borderTopWidth: 1, paddingTop: 12, gap: 4 },
});

export function Panel({ children }: { children: ReactNode }) {
  return <View style={styles.panel}>{children}</View>;
}

export function Field(props: TextInputProps) {
  return <TextInput autoCapitalize="none" autoCorrect={false} placeholderTextColor="#61736d"
    {...props} style={[styles.input, props.multiline && { textAlignVertical: "top", minHeight: 110 }, props.style]} />;
}

export function Button({ title, onPress, tone = "primary", disabled = false }: {
  title: string; onPress: () => void; tone?: "primary" | "quiet" | "danger"; disabled?: boolean;
}) {
  return <Pressable accessibilityRole="button" accessibilityState={{ disabled }} disabled={disabled}
    onPress={onPress} style={({ pressed }) => [styles.button, {
      opacity: disabled ? 0.42 : pressed ? 0.7 : 1,
      backgroundColor: tone === "quiet" ? "#e6eee8" : tone === "danger" ? red : green,
    }]}>
    <Text style={{ color: tone === "quiet" ? ink : "white", fontWeight: "700", fontSize: 15 }}>{title}</Text>
  </Pressable>;
}

export function message(e: unknown) {
  return e instanceof Error ? e.message : "操作失败，请重试。";
}
