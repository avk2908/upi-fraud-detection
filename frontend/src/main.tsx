import React from "react";
import { createRoot } from "react-dom/client";
import "./base.css";
import { useRoute } from "./lib/api";
import { Expo, Launcher } from "./Launcher";
import PayApp from "./pay/PayApp";
import OpsApp from "./ops/OpsApp";

function App() {
  const route = useRoute();
  if (route.startsWith("/pay")) return <PayApp />;
  if (route.startsWith("/ops")) return <OpsApp route={route} />;
  if (route.startsWith("/expo")) return <Expo />;
  return <Launcher />;
}

createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>);
