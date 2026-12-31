"use client";

import React, { useState } from "react";
import { ConfigProvider, Layout } from "antd";
import zhCN from "antd/locale/zh_CN";
import { BarsOutlined } from "@ant-design/icons";
import "./globals.css";
import { ChatProvider, useLayoutContext } from "./layout-context";
import AgentSelector from "./components/AgentSelector";
import SiderComponent from "./components/SiderComponent";

const { Header, Content } = Layout;

function ChatLayout({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const { agentId, selectAgent, ready } = useLayoutContext();

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <SiderComponent collapsed={collapsed} onCollapse={setCollapsed} />
      <Layout>
        <Header className="bg-white p-0 flex flex-nowrap">
          <BarsOutlined
            onClick={() => setCollapsed(!collapsed)}
            className="ml-4 text-xl"
            aria-label="展开或收起会话列表"
          />
          <div className="flex items-center ml-8 flex-none shrink-0">
            <span className="text-base">智能体：</span>
            <AgentSelector value={agentId} onChange={selectAgent} disabled={!ready} />
          </div>
        </Header>
        <Content className="m-4 p-6 bg-white min-h-[calc(100vh-120px)]">
          {children}
        </Content>
      </Layout>
    </Layout>
  );
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen">
        <ConfigProvider locale={zhCN}><ChatProvider><ChatLayout>{children}</ChatLayout></ChatProvider></ConfigProvider>
      </body>
    </html>
  );
}
