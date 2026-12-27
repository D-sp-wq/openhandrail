import { useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StatusBar, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { Companion } from "./Companion";
import { Assistant } from "./Assistant";
import { green, styles as s } from "./ui";

export default function App() {
  const [local, setLocal] = useState(false);
  return <SafeAreaProvider>
    <SafeAreaView style={s.page}>
      <StatusBar barStyle="dark-content" />
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <View style={{ paddingHorizontal: 20, paddingTop: 14, gap: 16 }}>
          <View style={s.row}>
            <View style={{ width: 7, height: 18, backgroundColor: green, borderRadius: 3 }} />
            <Text style={s.label}>OPENHANDRAIL</Text>
            <Text style={[s.hint, { marginLeft: "auto" }]}>本机访客</Text>
          </View>
          <View style={{ flexDirection: "row", borderBottomWidth: 1, borderColor: "#d9e1db" }}>
            {["桌面伴侣", "手机助手"].map((name, index) => {
              const selected = local === Boolean(index);
              return <Pressable key={name} accessibilityRole="tab" accessibilityState={{ selected }}
                onPress={() => setLocal(Boolean(index))} style={{ flex: 1, paddingVertical: 13, borderBottomWidth: 3,
                  borderColor: selected ? green : "transparent" }}>
                <Text style={[s.title, { textAlign: "center", color: selected ? green : "#687977" }]}>{name}</Text>
              </Pressable>;
            })}
          </View>
        </View>
        <ScrollView keyboardShouldPersistTaps="handled" style={{ display: local ? "none" : "flex" }} contentContainerStyle={s.content}>
          <Companion active={!local} />
        </ScrollView>
        <ScrollView keyboardShouldPersistTaps="handled" style={{ display: local ? "flex" : "none" }} contentContainerStyle={s.content}>
          <Assistant />
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  </SafeAreaProvider>;
}
