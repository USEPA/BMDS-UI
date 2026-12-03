import {inject, observer} from "mobx-react";
import PropTypes from "prop-types";
import React, {Component} from "react";
import {Toast} from "react-bootstrap";

@inject("mainStore")
@observer
class StatusToast extends Component {
    render() {
        const {mainStore} = this.props;
        return (
            <Toast
                style={
                    mainStore.toastVisible
                        ? {
                              position: "absolute",
                              top: "1em",
                              right: "1em",
                              width: 400,
                              zIndex: 1000,
                          }
                        : {display: "none"}
                }
                show={mainStore.toastVisible}
                onClose={mainStore.closeToast}>
                <Toast.Header className="bg-danger text-white" closeButton={false}>
                    {mainStore.toastHeader}
                </Toast.Header>
                <Toast.Body className="bg-white" style={{whiteSpace: "pre-line"}}>
                    {mainStore.toastMessage}
                </Toast.Body>
            </Toast>
        );
    }
}
StatusToast.propTypes = {
    mainStore: PropTypes.object,
};
export default StatusToast;
