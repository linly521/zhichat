import React from "react";
import { Layout, Menu } from "antd";
import NewChatButton from "./NewChatButton";
import SessionListItem from "./SessionListItem";
import { useLayoutContext } from "../layout-context";

interface SiderComponentProps {
  collapsed: boolean;
  onCollapse: (collapsed: boolean) => void;
}

export default function SiderComponent({ collapsed, onCollapse }: SiderComponentProps) {
  const { currentThreadId, sessions, selectSession, deleteSession, newChat, ready } = useLayoutContext();
  const items = [...sessions].reverse().map((session) => ({
    key: session.threadId,
    label: <SessionListItem session={session} onDelete={deleteSession} />,
  }));

  return (
    <Layout.Sider collapsible collapsed={collapsed} onCollapse={onCollapse} width={200}>
      {!collapsed && <div className="logo flex items-center justify-center h-16 text-white text-lg">智聊</div>}
      <NewChatButton collapsed={collapsed} onClick={newChat} disabled={!ready} />
      {!collapsed && (
        <Menu
          theme="dark"
          className="max-h-[calc(100vh-180px)] overflow-y-auto"
          selectedKeys={currentThreadId ? [currentThreadId] : []}
          mode="inline"
          items={items}
          onSelect={({ key }) => selectSession(key)}
        />
      )}
    </Layout.Sider>
  );
}
