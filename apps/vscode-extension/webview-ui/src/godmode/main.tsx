import React from "react";
import ReactDOM from "react-dom/client";
import { acquireVsCodeApiSingleton } from "../sharedVscodeApi";
import { installThemeSync } from "../theme";
import { GodModeApp } from "./GodModeApp";
import "../index.css";
import "./godmode.css";

const api = acquireVsCodeApiSingleton();
installThemeSync(document, window, message => api.postMessage(message));
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode><GodModeApp send={message => api.postMessage(message)} /></React.StrictMode>);
