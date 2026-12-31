import React from 'react';
import { Button } from 'antd';
import { PlusOutlined } from '@ant-design/icons';

interface NewChatButtonProps {
  collapsed: boolean;
  onClick: () => void;
  disabled?: boolean;
}

const NewChatButton: React.FC<NewChatButtonProps> = ({ collapsed, onClick, disabled }) => {
  return (
    <Button
      type="primary"
      onClick={onClick}
      disabled={disabled}
      icon={<PlusOutlined />}
      style={{ margin: "16px", width: collapsed ? "40px" : "calc(100% - 32px)" }}
      shape={collapsed ? "circle" : "round"}
    >
      {!collapsed && "新建对话"}
    </Button>
  );
};

export default NewChatButton;
