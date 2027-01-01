#pragma once

#include <Arduino.h>
#include <AccelStepper.h>
#include <MultiStepper.h>

constexpr uint8_t MOTOR_INTERFACE_TYPE = 1;

constexpr uint8_t R_STEP_PIN = 54;
constexpr uint8_t R_DIR_PIN = 55;
constexpr uint8_t R_ENABLE_PIN = 38;
constexpr uint8_t R_SWITCH_PIN = 3;
constexpr int32_t R_MIN_STEP_LIMIT = 0;
constexpr int32_t R_MAX_STEP_LIMIT = 20700;
constexpr float HOMING_SPEED = -600;
constexpr float INIT_SPEED = 800;
constexpr long R_OFFSET = -300;
constexpr long PHI_STEPS = 26500; // a full circle in steps

constexpr uint8_t PHI_STEP_PIN = 60;
constexpr uint8_t PHI_DIR_PIN = 61;
constexpr uint8_t PHI_ENABLE_PIN = 56;
constexpr uint8_t PHI_SWITCH_PIN = 2;

// power down the stepper drivers after this long without a move, 0 = never
constexpr unsigned long MOTOR_SLEEP_TIMEOUT_MS = 20000;

enum class MotorState {
    home,
    moveActive,
    idle,
    moveFinished
};

class MotorDrive {
    public:
        MotorDrive();
        void runLoop();
        void home();
        void start();
        void stop();
        void clear();
        void setPosition(const long& r, const long& phi);
        void updateSpeed(float speed);
        void resetPosition();
        int getCurrentAngle();
        long getRSteps() { return rMotor.currentPosition(); }
        long getPhiSteps() { return phiMotor.currentPosition(); }
        bool isHomed = false;
        MotorState mState = MotorState::home;

    private:
        AccelStepper rMotor;
        AccelStepper phiMotor;
        MultiStepper steppers;
        long position[2] = {0,0};
        bool homeSpeedSet = false;
        bool rHomed = false;
        bool phiHomed = false;
        uint8_t prevPhiStopVal = 1;

        bool motorsEnabled = true;
        unsigned long finishedAt = 0;

        void homeMotor();
        void runMotors();
        void finishMove();
        void setMotorsEnabled(bool enabled);
};