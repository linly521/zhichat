import React from 'react';
import { Dropdown, Button } from 'antd';
import { EllipsisOutlined } from '@ant-design/icons';

interface SessionListItemProps {
  session: { threadId: string; name: string; lastUpdated: number };
  onDelete: (threadId: string) => void;
}

const SessionListItem: React.FC<SessionListItemProps> = ({ session, onDelete }) => {
  return (
    <div className="flex items-center gap-2 w-full min-w-0 flex-1 overflow-visible">
      <span className="flex-1 overflow-hidden text-clip whitespace-nowrap min-w-0">
        {session.name}
      </span>
      <Dropdown
        className="shrink-0 w-6 ml-2 flex-none"
        menu={{
          items: [{ key: "delete", label: "删除", danger: true }],
          onClick: ({ domEvent }) => {
            domEvent.stopPropagation();
            onDelete(session.threadId);
          },
        }}
        trigger={["click"]}
      >
        <Button
          icon={<EllipsisOutlined />}
          shape="circle"
          size="small"
          aria-label={`会话操作：${session.name}`}
          onClick={(event) => event.stopPropagation()}
          style={{ flexShrink: 0, backgroundColor: "transparent", color: "#fff" }}
        />
      </Dropdown>
    </div>
  );
};

export default SessionListItem;
